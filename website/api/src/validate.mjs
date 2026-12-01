export const ENQUIRY_TYPES = Object.freeze({
  demo: "Demo request",
  support: "Product support",
  sales: "Team or enterprise rollout",
  other: "General enquiry"
});

export const TEAM_SIZES = Object.freeze(["Just me", "2–10", "11–50", "51–200", "200+"]);

export const LIMITS = Object.freeze({
  name: 100,
  email: 254,
  company: 120,
  messageMin: 10,
  messageMax: 5000
});

/** Submissions faster than this after page load are treated as automated. */
export const MIN_FILL_MS = 3000;

// Deliberately simple: one "@", no whitespace, and a dotted domain. SES does the real check.
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
// Control characters other than tab/newline never belong in a form field.
const CONTROL_CHARS = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g;

function text(value) {
  return typeof value === "string" ? value.replace(CONTROL_CHARS, "").trim() : "";
}

/** Collapses a value to one line so it is safe in an email subject or header. */
export function singleLine(value) {
  return text(value).replace(/[\r\n\t]+/g, " ").replace(/\s{2,}/g, " ");
}

/**
 * Validates a raw submission.
 *
 * Returns `{ spam: true }` for honeypot or time-trap hits so callers can answer as if the
 * message was accepted, `{ errors }` listing invalid field names, or `{ enquiry }` with
 * normalised values.
 */
export function validateSubmission(raw, now = Date.now()) {
  const input = raw && typeof raw === "object" ? raw : {};

  if (text(input.website) !== "") {
    return { spam: true };
  }

  const startedAt = Number.parseInt(text(input.startedAt), 10);
  // Empty when JavaScript is off; only judge values that look like real timestamps.
  if (Number.isFinite(startedAt) && startedAt > 0 && startedAt <= now && now - startedAt < MIN_FILL_MS) {
    return { spam: true };
  }

  const enquiry = {
    type: text(input.type),
    name: singleLine(input.name),
    email: singleLine(input.email).toLowerCase(),
    company: singleLine(input.company),
    teamSize: text(input.teamSize),
    message: text(input.message).replace(/\r\n?/g, "\n")
  };

  const errors = [];
  if (!Object.hasOwn(ENQUIRY_TYPES, enquiry.type)) errors.push("type");
  if (enquiry.name === "" || enquiry.name.length > LIMITS.name) errors.push("name");
  if (enquiry.email.length > LIMITS.email || !EMAIL_PATTERN.test(enquiry.email)) errors.push("email");
  if (enquiry.company.length > LIMITS.company) errors.push("company");
  if (enquiry.teamSize !== "" && !TEAM_SIZES.includes(enquiry.teamSize)) errors.push("teamSize");
  if (enquiry.message.length < LIMITS.messageMin || enquiry.message.length > LIMITS.messageMax) errors.push("message");
  if (text(input.consent) !== "yes") errors.push("consent");

  return errors.length > 0 ? { errors } : { enquiry };
}
