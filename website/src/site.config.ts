/** Single source of truth for site-wide constants. */
export const SITE = {
  name: "Auto Router",
  domain: "auto-router.duckdns.org",
  url: "https://auto-router.duckdns.org",
  tagline: "Route the bulk. Keep the judgment.",
  // Also the default meta description: keep it at 50–160 characters.
  description:
    "Context-aware routing for GitHub Copilot CLI and Claude Code: keep large reads and " +
    "repetitive generation off your expensive model, with reviewable decisions.",
  version: "0.3.5",
  repoUrl: "https://github.com/vishalneelkant/auto-router",
  contactEmail: "hello@auto-router.in",
  contactEndpoint: "/api/contact",
  // Set LinkedIn / X profile URLs when they exist; empty values are not rendered.
  social: {
    github: "https://github.com/vishalneelkant/auto-router",
    linkedin: "",
    x: "https://x.com/vishalneelkant"
  },
  install: {
    mac: {
      homebrew: [
        "brew install vishalneelkant/tap/auto-router",
        "auto-router install"
      ],
      uvx: "uvx --from git+https://github.com/vishalneelkant/auto-router.git auto-router install",
      antigravity: "brew install vishalneelkant/tap/auto-router && auto-router install --host antigravity"
    },
    windows: {
      uvx: "uvx --from git+https://github.com/vishalneelkant/auto-router.git auto-router install",
      pip: [
        "pip install --user git+https://github.com/vishalneelkant/auto-router.git",
        "auto-router install"
      ],
      antigravity: "uvx --from git+https://github.com/vishalneelkant/auto-router.git auto-router install --host antigravity"
    },
    codex: [
      "git clone https://github.com/vishalneelkant/auto-router.git",
      "cd auto-router",
      "codex plugin marketplace add ."
    ],
    copilot: "copilot plugin install vishalneelkant/auto-router",
    claude: [
      "claude plugin marketplace add https://github.com/vishalneelkant/auto-router.git",
      "claude plugin install auto-router@auto-router-marketplace --scope user"
    ]
  }
} as const;

export const NAV = [
  { href: "/features", label: "Features" },
  { href: "/savings-report", label: "Savings report" },
  { href: "/case-studies", label: "Case studies" },
  { href: "/blog", label: "Blog" },
  { href: "/#faq", label: "FAQ" }
] as const;

export const FOOTER_LINKS = [
  {
    title: "Product",
    links: [
      { href: "/features", label: "Features" },
      { href: "/savings-report", label: "Savings report" },
      { href: "/#get-started", label: "Install" },
      { href: "/contact?type=demo", label: "Request a demo" }
    ]
  },
  {
    title: "Resources",
    links: [
      { href: "/blog", label: "Blog" },
      { href: "/case-studies", label: "Case studies" },
      { href: "/#faq", label: "FAQ" },
      { href: "/rss.xml", label: "RSS feed" }
    ]
  },
  {
    title: "Trust",
    links: [
      { href: "/security", label: "Security" },
      { href: "/privacy", label: "Privacy" },
      { href: "/accessibility", label: "Accessibility" },
      { href: "/contact?type=support", label: "Support" }
    ]
  }
] as const;
