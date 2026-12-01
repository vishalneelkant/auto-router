import rss from "@astrojs/rss";
import type { APIContext } from "astro";
import { getCollection } from "astro:content";
import { SITE } from "../site.config";

export async function GET(context: APIContext) {
  const posts = (await getCollection("blog", ({ data }) => !data.draft)).sort(
    (a, b) => b.data.pubDate.valueOf() - a.data.pubDate.valueOf()
  );
  return rss({
    title: `${SITE.name} blog`,
    description: "Releases, engineering notes and industry insight from the Auto Router team.",
    site: context.site ?? SITE.url,
    // Page URLs have no trailing slash (astro.config trailingSlash: "never").
    trailingSlash: false,
    items: posts.map(post => ({
      title: post.data.title,
      description: post.data.description,
      pubDate: post.data.pubDate,
      categories: [post.data.category],
      link: `/blog/${post.id}`
    })),
    customData: "<language>en-gb</language>"
  });
}
