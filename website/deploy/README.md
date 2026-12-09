# Deploying auto-router.in on AWS EC2

The site runs on one Amazon Linux 2023 instance as two containers managed by Docker Compose:

| Container | Image | Role |
|-----------|-------|------|
| `nginx` | `site.Dockerfile` (Astro build stage → `nginx:1.28-alpine`) | Serves the static site over HTTPS, sets the security headers, rate-limits the contact form and proxies `/api/*` |
| `api` | `../api/Dockerfile` (`node:24-alpine`) | Validates contact-form posts and sends them through Amazon SES using the instance role |
| `certbot` | `certbot/certbot` (profile `tools`, run on demand) | Issues and renews the Let's Encrypt certificate |

```
Internet ──80/443──▶ nginx ──/api/contact──▶ api ──SES v2 (instance role)──▶ inbox
                       └── static files baked into the image
```

There is no SSH: the security group only opens 80 and 443, and you reach the box with SSM Session Manager.

## Files

| Path | Purpose |
|------|---------|
| `terraform/` | EC2 instance, Elastic IP, security group, IAM role, SES identity, optional Route 53 records |
| `terraform/user-data.sh.tftpl` | First-boot bootstrap: Docker + Compose/Buildx, clone, `.env`, logrotate, renewal timer, `docker compose up` |
| `docker-compose.yml` | The three services and their hardening (read-only API, dropped capabilities, log limits) |
| `nginx/` | `nginx.conf`, the site template, TLS and security-header snippets, certificate selection script |
| `scripts/init-letsencrypt.sh` | One-off: request the first certificate once DNS points at the instance |
| `scripts/renew-certificates.sh` | Renew and reload; run twice daily by `systemd/auto-router-renew.timer` |
| `scripts/update.sh` | Pull the deployed branch and rebuild |
| `scripts/deploy-to-instance.sh` | Ship this working copy to an existing instance over SSM (no Terraform, git or SSH needed) |
| `scripts/install-on-host.sh` | Run on the instance by `deploy-to-instance.sh`: installs Docker, swaps in the release, writes `.env`, enables boot/renewal units, starts the stack |
| `scripts/start-on-boot.sh` | Run at boot by `systemd/auto-router-site.service`: refreshes ephemeral IP in `.env` via IMDSv2 (if needed) and starts Compose |
| `logrotate/auto-router-site` | Rotates the nginx access and error logs daily and deletes them after 30 days |
| `.env.example` | Runtime settings; the real `deploy/.env` is never committed |

## Prerequisites

- An AWS account and credentials that can create EC2, IAM, SES and (optionally) Route 53 resources.
- Terraform 1.9 or later and the AWS CLI with the Session Manager plugin.
- Control of DNS for the domain.
- **Private repository only:** a read-only [deploy key](https://docs.github.com/authentication/connecting-to-github-with-ssh/managing-deploy-keys) for this repository.

## 1. Store the deploy key (private repository)

```bash
ssh-keygen -t ed25519 -N "" -C auto-router-site -f deploy_key
# Add deploy_key.pub to GitHub: Settings → Deploy keys → Add (leave "Allow write access" unticked).
aws ssm put-parameter --region ap-south-1 --type SecureString \
  --name /auto-router-site/github-deploy-key --value file://deploy_key
rm deploy_key
```

The instance role may read only that parameter. If the repository is public, set `repo_url` to the `https://` URL and `git_ssh_key_parameter = ""` instead.

## 2. Create the infrastructure

```bash
cd website/deploy/terraform
cp terraform.tfvars.example terraform.tfvars   # edit the addresses
terraform init
terraform apply
```

Terraform creates:

- a `t3.small` instance from the latest AL2023 AMI, with IMDSv2 required (hop limit 2 so the API container can reach it), an encrypted gp3 root volume and detailed monitoring;
- an Elastic IP;
- a security group allowing 80/443 over IPv4 and IPv6, and nothing else inbound;
- an instance role with `AmazonSSMManagedInstanceCore`, `ses:SendEmail` limited to the domain identity, the recipient identity and the configuration set, with `ses:FromAddress` pinned to `contact_from`, and `ssm:GetParameter` for the deploy key only;
- an SES domain identity with Easy DKIM (`create_ses_identity`);
- the apex/www A records and DKIM CNAMEs, when `route53_zone_id` is set.

User data runs on first boot and takes a few minutes. Follow it with:

```bash
$(terraform output -raw ssm_session_command)
sudo tail -f /var/log/auto-router-bootstrap.log
```

Until a certificate is issued, nginx serves a temporary self-signed certificate.

Keep the Terraform state somewhere safe (for example an S3 backend). It contains the instance's user data, which includes the contact addresses but no secrets.

## 3. DNS

Unless Terraform manages Route 53, create the records listed by:

```bash
terraform output dns_records
```

- `A` for `auto-router.in` and `www.auto-router.in` → the Elastic IP.
- Three DKIM `CNAME` records → `*.dkim.amazonses.com`.

Recommended for mail deliverability:

- `TXT _dmarc.auto-router.in` → `v=DMARC1; p=quarantine; rua=mailto:dmarc@auto-router.in`.
- An `SPF` record only if you also configure a custom MAIL FROM domain.

## 4. Amazon SES

1. Wait for the domain identity to show **Verified** in the SES console. This needs the DKIM records.
2. New accounts are in the **SES sandbox**, which only delivers to verified addresses. Either:
   - verify `contact_to` (SES console → Identities → Create identity → Email address), or
   - [request production access](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html).
3. When the inbox is on the same domain, no further verification is needed once out of the sandbox.

Delivery failures never reach the visitor as details: the form shows a generic error and the API logs only the error name.

## 5. Issue the HTTPS certificate

Once both A records resolve to the Elastic IP:

```bash
$(terraform output -raw ssm_session_command)
sudo -i
cd /opt/auto-router/website/deploy
STAGING=1 bash scripts/init-letsencrypt.sh   # optional dry run against Let's Encrypt staging
bash scripts/init-letsencrypt.sh
```

The script brings the stack up, requests a certificate for the apex and `www` through the ACME webroot, and restarts nginx. `40-select-certificate.sh` then uses the Let's Encrypt certificate instead of the self-signed one.

`auto-router-renew.timer` runs `renew-certificates.sh` twice a day. Check it with `systemctl list-timers auto-router-renew.timer`.

## 6. Smoke test

```bash
curl -sI https://auto-router.in | grep -iE 'strict-transport|content-security|x-frame'
curl -sI http://auto-router.in            # 301 → https://auto-router.in/
curl -sI https://www.auto-router.in       # 301 → https://auto-router.in/
curl -s  https://auto-router.in/api/health
```

Then send a test enquiry from https://auto-router.in/contact and confirm it arrives.

## Deploying to an existing instance

Use this instead of steps 1–2 when the instance already exists. `scripts/deploy-to-instance.sh` bundles your working copy of `website/` and uploads it to a private S3 bucket. It then tells the instance, through SSM Run Command, to download it with a presigned URL that is valid for 15 minutes and run `install-on-host.sh`. The bucket, `auto-router-deploy-<account>-<region>`, is created on first use with public access blocked, and uploads expire after a day.

The instance needs:

- the SSM agent, which is preinstalled on Amazon Linux 2023 and Ubuntu;
- an instance role with `AmazonSSMManagedInstanceCore`;
- outbound HTTPS;
- for the contact form, `ses:SendEmail` on that role and an IMDS hop limit of 2, so the API container can use the role.

Docker, Compose and Buildx are installed if they're missing.

From Git Bash, Linux or macOS, signed in to the target account:

```bash
aws login            # or: aws sso login --profile <profile>
AWS_PROFILE=<profile> INSTANCE_ID=i-0d5b4554cc4589fd0 AWS_REGION=ap-southeast-2 \
  EXPECTED_ACCOUNT=762591947223 OPEN_PORTS=1 \
  bash website/deploy/scripts/deploy-to-instance.sh
```

What the script does:

- **Checks:** that the account and instance are right and the instance is Online in SSM; it stops with a hint if they aren't.
- **Ports:** `OPEN_PORTS=1` adds 80 and 443 to the instance's first security group.
- **Domain:** without `DOMAIN`, the site is served on the instance's public IP with a self-signed certificate.
- **Logs:** the last 40 lines of the remote log are printed. The full log is in `/var/log/auto-router-deploy.log` on the instance.
- **Rollback:** the previous release is kept in `/opt/auto-router/website.previous`.
- **Updates:** rerun the script; `update.sh` only applies to git-based installs.

Once DNS points at an Elastic IP on the instance, rerun with `DOMAIN=auto-router.in`, then follow steps 4–5 for SES and the certificate.

## Operations

| Task | Command (as root in `/opt/auto-router/website/deploy`) |
|------|------------|
| Deploy the latest commit of `DEPLOY_REF` | `bash scripts/update.sh` |
| Status | `docker compose ps` |
| Container logs | `docker compose logs --tail 100 api nginx` |
| Access log | `tail -f logs/access.log` |
| Change settings | Edit `.env`, then `docker compose up -d` |
| Validate nginx config | `docker compose exec nginx nginx -t` |
| Restart | `docker compose restart` |

User data only runs on first boot, and Terraform ignores later changes to it and to the AMI. To change settings on a running instance, edit `deploy/.env` there. To rebuild from scratch, run `terraform apply -replace=aws_instance.site`; the Elastic IP stays the same, and you then rerun step 5.

Patch the OS with `dnf upgrade --releasever=latest -y`. Afterwards, reboot if a new kernel was installed; the containers restart automatically.

### Data retention

- nginx writes the access log in `logs/`. It records the IP, time, URL, referrer and user agent, never form contents.
- The access log is rotated daily and deleted after 30 days, as stated on the privacy page.
- Docker caps container logs at 3 × 10 MB per container.
- The API keeps nothing: each enquiry exists only as the email in the `contact_to` inbox, which you should delete after 12 months.

### Security notes

- Both containers drop every Linux capability except the few nginx needs, and set `no-new-privileges`. The API runs read-only as a non-root user.
- The CSP allows only same-origin scripts, styles, images and connections. The site ships no inline scripts or styles, so any new markup must follow that rule, and CI checks it.
- nginx allows 10 contact posts per minute per IP (burst 5). The API adds its own limit of `RATE_LIMIT_MAX` per `RATE_LIMIT_WINDOW_SECONDS`, plus a honeypot field, a fill-time check and an `Origin` allowlist.

## Running the stack locally

```bash
cd website/deploy
cp .env.example .env
# set DOMAIN=localhost, HTTP_PORT=8080, HTTPS_PORT=8443
docker compose up -d --build
# open https://localhost:8443 (self-signed certificate)
```

Contact submissions return 502 locally unless the container has AWS credentials for SES.
