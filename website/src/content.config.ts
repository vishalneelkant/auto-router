import { defineCollection } from "astro:content";
import { glob } from "astro/loaders";
import { z } from "astro/zod";

const blog = defineCollection({
  loader: glob({ base: "./src/content/blog", pattern: "**/*.md" }),
  schema: z.object({
    title: z.string().max(90),
    description: z.string().min(50).max(170),
    pubDate: z.coerce.date(),
    updatedDate: z.coerce.date().optional(),
    category: z.enum(["Release", "Engineering", "Guide", "Industry"]),
    readingMinutes: z.number().int().positive(),
    draft: z.boolean().default(false)
  })
});

const caseStudies = defineCollection({
  loader: glob({ base: "./src/content/case-studies", pattern: "**/*.md" }),
  schema: z.object({
    title: z.string(),
    description: z.string().min(50).max(170),
    customer: z.string(),
    industry: z.string(),
    /** True for illustrative samples that must render with a visible "Sample" badge. */
    placeholder: z.boolean(),
    order: z.number().int(),
    metrics: z.array(z.object({ value: z.string(), label: z.string() })).min(1).max(4)
  })
});

export const collections = { blog, "case-studies": caseStudies };
