data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

data "aws_ssm_parameter" "al2023_ami" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

data "aws_vpc" "selected" {
  id      = var.vpc_id
  default = var.vpc_id == null ? true : null
}

data "aws_subnets" "selected" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.selected.id]
  }
}

locals {
  subnet_id     = coalesce(var.subnet_id, sort(data.aws_subnets.selected.ids)[0])
  ses_arn       = "arn:${data.aws_partition.current.partition}:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}"
  git_key_param = var.git_ssh_key_parameter

  # Sandbox accounts also authorise against the recipient identity, so it is listed explicitly.
  ses_resources = concat(
    ["${local.ses_arn}:identity/${var.domain}", "${local.ses_arn}:identity/${var.contact_to}"],
    var.ses_configuration_set == "" ? [] : ["${local.ses_arn}:configuration-set/${var.ses_configuration_set}"],
  )
}

# ---------------------------------------------------------------- network

resource "aws_security_group" "site" {
  name        = "${var.name}-web"
  description = "HTTP and HTTPS to the auto-router.in site. No SSH: use SSM Session Manager."
  vpc_id      = data.aws_vpc.selected.id
}

resource "aws_vpc_security_group_ingress_rule" "web_ipv4" {
  for_each = { for pair in setproduct([80, 443], var.ingress_ipv4_cidrs) : "${pair[0]}-${pair[1]}" => pair }

  security_group_id = aws_security_group.site.id
  ip_protocol       = "tcp"
  from_port         = each.value[0]
  to_port           = each.value[0]
  cidr_ipv4         = each.value[1]
}

resource "aws_vpc_security_group_ingress_rule" "web_ipv6" {
  for_each = { for pair in setproduct([80, 443], var.ingress_ipv6_cidrs) : "${pair[0]}-${pair[1]}" => pair }

  security_group_id = aws_security_group.site.id
  ip_protocol       = "tcp"
  from_port         = each.value[0]
  to_port           = each.value[0]
  cidr_ipv6         = each.value[1]
}

resource "aws_vpc_security_group_egress_rule" "all_ipv4" {
  security_group_id = aws_security_group.site.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_egress_rule" "all_ipv6" {
  security_group_id = aws_security_group.site.id
  ip_protocol       = "-1"
  cidr_ipv6         = "::/0"
}

# ---------------------------------------------------------------- IAM

data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "site" {
  name               = "${var.name}-instance"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "ssm_core" {
  role       = aws_iam_role.site.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "site" {
  statement {
    sid       = "SendContactEmail"
    actions   = ["ses:SendEmail"]
    resources = local.ses_resources

    condition {
      test     = "StringEquals"
      variable = "ses:FromAddress"
      values   = [var.contact_from]
    }
  }

  dynamic "statement" {
    for_each = local.git_key_param == "" ? [] : [local.git_key_param]
    content {
      sid       = "ReadDeployKey"
      actions   = ["ssm:GetParameter"]
      resources = ["arn:${data.aws_partition.current.partition}:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${statement.value}"]
    }
  }
}

resource "aws_iam_role_policy" "site" {
  name   = "${var.name}-app"
  role   = aws_iam_role.site.id
  policy = data.aws_iam_policy_document.site.json
}

resource "aws_iam_instance_profile" "site" {
  name = "${var.name}-instance"
  role = aws_iam_role.site.name
}

# ---------------------------------------------------------------- instance

resource "aws_instance" "site" {
  ami                    = data.aws_ssm_parameter.al2023_ami.insecure_value
  instance_type          = var.instance_type
  subnet_id              = local.subnet_id
  vpc_security_group_ids = [aws_security_group.site.id]
  iam_instance_profile   = aws_iam_instance_profile.site.name
  monitoring             = true

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
    # The contact API runs behind Docker's bridge network, which adds one hop to IMDS.
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_size_gb
    encrypted             = true
    delete_on_termination = true
  }

  user_data = templatefile("${path.module}/user-data.sh.tftpl", {
    aws_region             = var.aws_region
    domain                 = var.domain
    letsencrypt_email      = var.letsencrypt_email
    contact_from           = var.contact_from
    contact_to             = var.contact_to
    ses_configuration_set  = var.ses_configuration_set
    repo_url               = var.repo_url
    repo_ref               = var.repo_ref
    git_ssh_key_parameter  = local.git_key_param
    docker_compose_version = var.docker_compose_version
    docker_buildx_version  = var.docker_buildx_version
  })

  tags = {
    Name = var.name
  }

  lifecycle {
    # User data only runs on first boot; later changes are made on the instance (see README).
    ignore_changes = [ami, user_data]
  }
}

resource "aws_eip" "site" {
  domain   = "vpc"
  instance = aws_instance.site.id

  tags = {
    Name = var.name
  }
}

# ---------------------------------------------------------------- SES

resource "aws_sesv2_email_identity" "domain" {
  count          = var.create_ses_identity ? 1 : 0
  email_identity = var.domain
}

# ---------------------------------------------------------------- optional DNS

resource "aws_route53_record" "apex" {
  count   = var.route53_zone_id == "" ? 0 : 1
  zone_id = var.route53_zone_id
  name    = var.domain
  type    = "A"
  ttl     = 300
  records = [aws_eip.site.public_ip]
}

resource "aws_route53_record" "www" {
  count   = var.route53_zone_id == "" ? 0 : 1
  zone_id = var.route53_zone_id
  name    = "www.${var.domain}"
  type    = "A"
  ttl     = 300
  records = [aws_eip.site.public_ip]
}

resource "aws_route53_record" "dkim" {
  count   = var.route53_zone_id != "" && var.create_ses_identity ? 3 : 0
  zone_id = var.route53_zone_id
  name    = "${aws_sesv2_email_identity.domain[0].dkim_signing_attributes[0].tokens[count.index]}._domainkey.${var.domain}"
  type    = "CNAME"
  ttl     = 1800
  records = ["${aws_sesv2_email_identity.domain[0].dkim_signing_attributes[0].tokens[count.index]}.dkim.amazonses.com"]
}
