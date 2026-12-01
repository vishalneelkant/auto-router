variable "aws_region" {
  description = "Region for the instance and the SES identity. Must match AWS_REGION used by the contact API."
  type        = string
  default     = "ap-south-1"
}

variable "name" {
  description = "Name prefix for every resource."
  type        = string
  default     = "auto-router-site"
}

variable "domain" {
  description = "Apex domain the site is served on. www.<domain> redirects to it."
  type        = string
  default     = "auto-router.in"

  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.domain))
    error_message = "domain must be a lower-case DNS name such as auto-router.in."
  }
}

variable "letsencrypt_email" {
  description = "Address that receives Let's Encrypt expiry notices."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$", var.letsencrypt_email))
    error_message = "letsencrypt_email must be a plain email address."
  }
}

variable "contact_from" {
  description = "Sender address for contact-form email. Must belong to var.domain, which Terraform verifies in SES."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$", var.contact_from)) && endswith(lower(var.contact_from), "@${var.domain}")
    error_message = "contact_from must be a plain email address at var.domain."
  }
}

variable "contact_to" {
  description = "Inbox that receives contact-form enquiries. While SES is in the sandbox it must also be a verified identity."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$", var.contact_to))
    error_message = "contact_to must be a plain email address."
  }
}

variable "ses_configuration_set" {
  description = "Optional existing SES configuration set name for delivery metrics. Empty disables it."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[A-Za-z0-9_-]*$", var.ses_configuration_set))
    error_message = "ses_configuration_set may contain only letters, digits, '-' and '_'."
  }
}

variable "repo_url" {
  description = "Git URL the instance clones. Use the SSH form with git_ssh_key_parameter for a private repository, or an https URL for a public one."
  type        = string
  default     = "git@github.com:Vishal-Neelkanth_teradata/auto-router.git"

  validation {
    condition     = can(regex("^(https://|git@github\\.com:)[A-Za-z0-9._/:-]+$", var.repo_url))
    error_message = "repo_url must be an https:// URL or a git@github.com: SSH URL."
  }
}

variable "repo_ref" {
  description = "Branch the instance deploys and scripts/update.sh tracks."
  type        = string
  default     = "main"

  validation {
    condition     = can(regex("^[A-Za-z0-9._/-]+$", var.repo_ref))
    error_message = "repo_ref must be a plain branch name."
  }
}

variable "git_ssh_key_parameter" {
  description = "SSM Parameter Store SecureString holding a read-only GitHub deploy key (private key text). Empty when repo_url is public https."
  type        = string
  default     = "/auto-router-site/github-deploy-key"

  validation {
    condition     = var.git_ssh_key_parameter == "" || can(regex("^/[A-Za-z0-9_./-]+$", var.git_ssh_key_parameter))
    error_message = "git_ssh_key_parameter must be empty or an absolute parameter name such as /auto-router-site/github-deploy-key."
  }
}

variable "instance_type" {
  description = "EC2 instance type (x86_64). t3.small has enough memory to build both images on the instance."
  type        = string
  default     = "t3.small"
}

variable "root_volume_size_gb" {
  description = "Size of the encrypted gp3 root volume."
  type        = number
  default     = 20
}

variable "vpc_id" {
  description = "VPC to launch in. Null uses the account's default VPC."
  type        = string
  default     = null
}

variable "subnet_id" {
  description = "Public subnet to launch in. Null picks the first subnet of the VPC."
  type        = string
  default     = null
}

variable "ingress_ipv4_cidrs" {
  description = "IPv4 ranges allowed to reach ports 80 and 443."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "ingress_ipv6_cidrs" {
  description = "IPv6 ranges allowed to reach ports 80 and 443."
  type        = list(string)
  default     = ["::/0"]
}

variable "create_ses_identity" {
  description = "Create the SES domain identity (Easy DKIM) for var.domain. Disable if it already exists."
  type        = bool
  default     = true
}

variable "route53_zone_id" {
  description = "Optional Route 53 hosted zone for var.domain. When set, Terraform creates the A and DKIM records; otherwise create them from the outputs."
  type        = string
  default     = ""
}

variable "docker_compose_version" {
  description = "Docker Compose plugin release installed on the instance (Amazon Linux's docker package does not ship it)."
  type        = string
  default     = "v5.1.3"
}

variable "docker_buildx_version" {
  description = "Docker Buildx plugin release installed on the instance."
  type        = string
  default     = "v0.34.0"
}
