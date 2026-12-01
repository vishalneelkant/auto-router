#!/usr/bin/env bash
# Deploys this working copy of website/ to an existing EC2 instance over SSM Session Manager:
# no SSH, no git clone and no deploy key on the instance. Use it for an instance that Terraform
# did not create (or to ship uncommitted changes); see deploy/README.md.
#
#   AWS_PROFILE=<profile> INSTANCE_ID=i-0123 AWS_REGION=ap-southeast-2 \
#     bash website/deploy/scripts/deploy-to-instance.sh
#
# Optional settings:
#   DOMAIN             public hostname (default: the instance's public IP, self-signed certificate)
#   CONTACT_FROM       SES sender address        (default: no-reply@<DOMAIN or auto-router.in>)
#   CONTACT_TO         inbox for enquiries       (default: hello@<DOMAIN or auto-router.in>)
#   LETSENCRYPT_EMAIL  certificate expiry notices (default: CONTACT_TO)
#   SES_REGION         SES region for the API    (default: AWS_REGION)
#   STAGING_BUCKET     private S3 bucket for the upload (default: created as
#                      auto-router-deploy-<account>-<region>, objects expire after a day)
#   OPEN_PORTS=1       add 80/443 from anywhere to the instance's first security group
#   EXPECTED_ACCOUNT   refuse to run unless the credentials belong to this account
#
# Requires the AWS CLI v2 and an instance that is Online in SSM (instance role with
# AmazonSSMManagedInstanceCore and outbound HTTPS). Works from Linux, macOS and Git Bash.
set -euo pipefail
export MSYS_NO_PATHCONV=1

: "${INSTANCE_ID:?Set INSTANCE_ID, for example i-0123456789abcdef0}"
: "${AWS_REGION:?Set AWS_REGION, for example ap-southeast-2}"
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION" AWS_PAGER=""

WEBSITE_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
UPLOADED=""

log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
# The AWS CLI on Windows needs native paths for file:// arguments.
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi; }
json_string() { local s=${1//\\/\\\\}; s=${s//\"/\\\"}; s=${s//$'\n'/\\n}; printf '"%s"' "$s"; }

cleanup() {
  if [[ -n $UPLOADED ]]; then aws s3 rm --quiet "$UPLOADED" || true; fi
  rm -rf "$WORK"
}
trap cleanup EXIT

log "Checking credentials and the instance"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
if [[ -n ${EXPECTED_ACCOUNT:-} && $ACCOUNT != "$EXPECTED_ACCOUNT" ]]; then
  die "credentials are for account $ACCOUNT, expected $EXPECTED_ACCOUNT"
fi
read -r STATE PUBLIC_IP PROFILE_ARN < <(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].[State.Name, PublicIpAddress, IamInstanceProfile.Arn]' --output text)
[[ $STATE == running ]] || die "$INSTANCE_ID is $STATE, not running"
[[ $PUBLIC_IP != None ]] || die "$INSTANCE_ID has no public IP address"
PING=$(aws ssm describe-instance-information --filters "Key=InstanceIds,Values=$INSTANCE_ID" \
  --query 'InstanceInformationList[0].PingStatus' --output text)
if [[ $PING != Online ]]; then
  die "$INSTANCE_ID is not Online in SSM (status: $PING, instance profile: $PROFILE_ARN). Attach a role with AmazonSSMManagedInstanceCore and allow outbound HTTPS, then retry."
fi
log "Account $ACCOUNT, $INSTANCE_ID running at $PUBLIC_IP, SSM Online"

DOMAIN=${DOMAIN:-$PUBLIC_IP}
MAIL_DOMAIN=$DOMAIN
[[ $DOMAIN =~ ^[0-9.]+$ ]] && MAIL_DOMAIN=auto-router.in
CONTACT_FROM=${CONTACT_FROM:-no-reply@$MAIL_DOMAIN}
CONTACT_TO=${CONTACT_TO:-hello@$MAIL_DOMAIN}
LETSENCRYPT_EMAIL=${LETSENCRYPT_EMAIL:-$CONTACT_TO}
SES_REGION=${SES_REGION:-$AWS_REGION}
SES_CONFIGURATION_SET=${SES_CONFIGURATION_SET:-}

# These values are written into the remote command, so only plain hostnames and addresses pass.
[[ $DOMAIN =~ ^[A-Za-z0-9.-]+$ ]] || die "DOMAIN must be a hostname or IPv4 address"
for address in "$CONTACT_FROM" "$CONTACT_TO" "$LETSENCRYPT_EMAIL"; do
  [[ $address =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$ ]] || die "not a plain email address: $address"
done
[[ $SES_REGION =~ ^[a-z0-9-]+$ ]] || die "SES_REGION is not a region name"
[[ $SES_CONFIGURATION_SET =~ ^[A-Za-z0-9_-]*$ ]] || die "SES_CONFIGURATION_SET has invalid characters"

if [[ ${OPEN_PORTS:-0} == 1 ]]; then
  SG=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
    --query 'Reservations[0].Instances[0].SecurityGroups[0].GroupId' --output text)
  log "Opening 80 and 443 on $SG"
  for port in 80 443; do
    aws ec2 authorize-security-group-ingress --group-id "$SG" --ip-permissions \
      "IpProtocol=tcp,FromPort=$port,ToPort=$port,IpRanges=[{CidrIp=0.0.0.0/0,Description=auto-router-site}],Ipv6Ranges=[{CidrIpv6=::/0,Description=auto-router-site}]" \
      >/dev/null 2>"$WORK/sg.err" || grep -q InvalidPermission.Duplicate "$WORK/sg.err" || { cat "$WORK/sg.err" >&2; exit 1; }
  done
fi

BUCKET=${STAGING_BUCKET:-auto-router-deploy-$ACCOUNT-$AWS_REGION}
if ! aws s3api head-bucket --bucket "$BUCKET" >/dev/null 2>&1; then
  [[ -z ${STAGING_BUCKET:-} ]] || die "staging bucket $BUCKET does not exist or is not accessible"
  log "Creating private staging bucket $BUCKET"
  if [[ $AWS_REGION == us-east-1 ]]; then
    aws s3api create-bucket --bucket "$BUCKET" >/dev/null
  else
    aws s3api create-bucket --bucket "$BUCKET" --create-bucket-configuration "LocationConstraint=$AWS_REGION" >/dev/null
  fi
  aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  printf '{"Rules":[{"ID":"expire-uploads","Status":"Enabled","Filter":{"Prefix":""},"Expiration":{"Days":1}}]}' >"$WORK/lifecycle.json"
  aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" \
    --lifecycle-configuration "file://$(native "$WORK/lifecycle.json")"
fi

log "Bundling $WEBSITE_DIR"
tar -czf "$WORK/website.tar.gz" -C "$WEBSITE_DIR" \
  --exclude=./node_modules --exclude=./api/node_modules --exclude=./e2e \
  --exclude=./dist --exclude=./.astro \
  --exclude=./deploy/.env --exclude=./deploy/logs \
  --exclude=./deploy/terraform/.terraform --exclude='*.tfstate*' --exclude='*.tfvars' \
  .
KEY="releases/website-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
UPLOADED="s3://$BUCKET/$KEY"
aws s3 cp --quiet "$(native "$WORK/website.tar.gz")" "$UPLOADED"
# The instance downloads through a short-lived URL, so its role needs no S3 access.
URL=$(aws s3 presign "$UPLOADED" --expires-in 900)

log "Running the install on $INSTANCE_ID (Docker build takes a few minutes)"
REMOTE=$(cat <<EOF
set -eu
STAGE=\$(mktemp -d)
curl -fsSL -o "\$STAGE/website.tar.gz" '$URL'
mkdir "\$STAGE/website"
tar --no-same-owner -xzf "\$STAGE/website.tar.gz" -C "\$STAGE/website"
chmod 0755 "\$STAGE"/website/deploy/scripts/*.sh
export DOMAIN='$DOMAIN' AWS_REGION='$SES_REGION' CONTACT_FROM='$CONTACT_FROM' CONTACT_TO='$CONTACT_TO' LETSENCRYPT_EMAIL='$LETSENCRYPT_EMAIL' SES_CONFIGURATION_SET='$SES_CONFIGURATION_SET'
bash "\$STAGE/website/deploy/scripts/install-on-host.sh" "\$STAGE/website"
rm -rf "\$STAGE"
EOF
)
printf '{"commands":[%s],"executionTimeout":["3600"]}' "$(json_string "$REMOTE")" >"$WORK/params.json"
COMMAND_ID=$(aws ssm send-command --instance-ids "$INSTANCE_ID" --document-name AWS-RunShellScript \
  --comment "auto-router website deploy" --parameters "file://$(native "$WORK/params.json")" \
  --query Command.CommandId --output text)

STATUS=Pending
for _ in $(seq 1 180); do
  sleep 10
  STATUS=$(aws ssm get-command-invocation --command-id "$COMMAND_ID" --instance-id "$INSTANCE_ID" \
    --query Status --output text 2>/dev/null || echo Pending)
  case $STATUS in Pending | InProgress | Delayed) printf '.' ;; *) break ;; esac
done
echo
log "Remote command status: $STATUS"
if [[ $STATUS != Success ]]; then
  DETAILS=$(aws ssm get-command-invocation --command-id "$COMMAND_ID" --instance-id "$INSTANCE_ID" \
    --query '[StatusDetails, ResponseCode]' --output text)
  printf 'Remote details: %s\n' "$DETAILS"
  die "remote install finished with status $STATUS (full log: /var/log/auto-router-deploy.log on the instance)"
fi

log "Smoke test from here"
curl -sSk -o /dev/null -w "https://$PUBLIC_IP/ -> %{http_code}\n" --max-time 15 "https://$PUBLIC_IP/" \
  || echo "Not reachable from here: check that the security group allows 80/443 (or rerun with OPEN_PORTS=1)."
log "Deployed. Site: https://$DOMAIN/ (instance $PUBLIC_IP)"
if [[ $DOMAIN == "$PUBLIC_IP" ]]; then
  echo "Served with a self-signed certificate. Point DNS at an Elastic IP and rerun with DOMAIN=<name>, then run scripts/init-letsencrypt.sh on the instance."
fi