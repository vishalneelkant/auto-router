import { SESv2Client, SendEmailCommand } from "@aws-sdk/client-sesv2";
import { ENQUIRY_TYPES, singleLine } from "./validate.mjs";

/** Builds the plain-text notification for one validated enquiry. */
export function composeEmail(enquiry, { to, from, siteName = "auto-router.in" }) {
  const label = ENQUIRY_TYPES[enquiry.type];
  const subject = singleLine(`[${siteName}] ${label} from ${enquiry.name}${enquiry.company ? ` (${enquiry.company})` : ""}`);
  const body = [
    `Type:      ${label}`,
    `Name:      ${enquiry.name}`,
    `Email:     ${enquiry.email}`,
    `Company:   ${enquiry.company || "-"}`,
    `Team size: ${enquiry.teamSize || "-"}`,
    "",
    enquiry.message,
    "",
    "--",
    `Sent from the contact form on ${siteName}. Reply to this email to answer the sender.`
  ].join("\n");

  return {
    FromEmailAddress: from,
    Destination: { ToAddresses: [to] },
    ReplyToAddresses: [enquiry.email],
    Content: {
      Simple: {
        Subject: { Data: subject, Charset: "UTF-8" },
        Body: { Text: { Data: body, Charset: "UTF-8" } }
      }
    }
  };
}

/** Returns a `send(enquiry)` function backed by Amazon SES v2. */
export function createSesMailer({ region, to, from, configurationSet, client = new SESv2Client({ region }) }) {
  return async function send(enquiry) {
    const input = composeEmail(enquiry, { to, from });
    if (configurationSet) input.ConfigurationSetName = configurationSet;
    await client.send(new SendEmailCommand(input));
  };
}
