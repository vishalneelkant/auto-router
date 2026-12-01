/**
 * PLACEHOLDER social proof. These are illustrative samples, not real customers.
 * Every entry renders with a visible "Sample" badge. Replace with approved,
 * attributable quotes before launch and set `placeholder: false`.
 */
export interface Testimonial {
  quote: string;
  role: string;
  company: string;
  placeholder: boolean;
}

export const TESTIMONIALS: Testimonial[] = [
  {
    quote:
      "Our agents stopped dumping whole service files into the main context. Reviews feel sharper and the dashboard finally shows us where credits go.",
    role: "Engineering lead",
    company: "Payments platform team",
    placeholder: true
  },
  {
    quote:
      "What sold us was the determinism. We can read the thresholds, we know debugging never leaves the parent model, and nothing writes to our tree without review.",
    role: "Staff engineer",
    company: "Data infrastructure group",
    placeholder: true
  },
  {
    quote:
      "Install took a minute for each developer. No new vendor review, no API key — it rides on the CLIs we already had approved.",
    role: "Developer productivity manager",
    company: "Enterprise SaaS company",
    placeholder: true
  }
];
