output "public_ip" {
  description = "Elastic IP to point the apex and www A records at."
  value       = aws_eip.site.public_ip
}

output "instance_id" {
  description = "EC2 instance running the site."
  value       = aws_instance.site.id
}

output "ssm_session_command" {
  description = "Open a shell on the instance (no SSH port is exposed)."
  value       = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.site.id}"
}

output "dns_records" {
  description = "Records to create at your DNS provider when route53_zone_id is not set."
  value = concat(
    [
      { name = var.domain, type = "A", value = aws_eip.site.public_ip },
      { name = "www.${var.domain}", type = "A", value = aws_eip.site.public_ip },
    ],
    var.create_ses_identity ? [
      for token in aws_sesv2_email_identity.domain[0].dkim_signing_attributes[0].tokens :
      { name = "${token}._domainkey.${var.domain}", type = "CNAME", value = "${token}.dkim.amazonses.com" }
    ] : [],
  )
}
