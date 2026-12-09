// @ts-check
import { defineConfig } from "astro/config";
import sitemap from "@astrojs/sitemap";

export default defineConfig({
  site: "https://auto-router.duckdns.org",
  output: "static",
  trailingSlash: "never",
  // Keep HTML-aware whitespace handling so inline elements keep their spaces.
  compressHTML: true,
  build: {
    format: "file",
    // External stylesheets only: allows a strict `style-src 'self'` Content-Security-Policy.
    inlineStylesheets: "never"
  },
  integrations: [
    sitemap({
      // Keep noindex pages (404, form results, sample case studies) out of the sitemap.
      filter: page => !/\/(404|contact\/(thanks|error)|case-studies\/sample-[^/]+)\/?$/.test(page)
    })
  ],
  markdown: {
    // Prism emits class-based tokens; Shiki's inline style attributes would violate the CSP.
    syntaxHighlight: "prism"
  },
  vite: {
    build: {
      // Never inline scripts or assets as data: URIs, so the CSP needs no 'unsafe-inline' or data:.
      assetsInlineLimit: 0
    }
  }
});
