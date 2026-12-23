import { source } from "@/lib/source";
import {
  DocsBody,
  DocsDescription,
  DocsPage,
  DocsTitle,
} from "fumadocs-ui/page";
import { notFound } from "next/navigation";
import { getMDXComponents } from "@/mdx-components";
import { MarkdownCopyButton, ViewOptionsPopover } from "@/components/ai/page-actions";
import type { Metadata } from "next";

export default async function Page(props: {
  params: Promise<{ slug?: string[] }>;
}) {
  const params = await props.params;
  const page = source.getPage(params.slug);
  if (!page) notFound();

  const MDXContent = page.data.body;
  const markdownUrl = `${page.url}.md`;
  const githubUrl = `https://github.com/nandan-varma/ipa-forge/blob/main/docs/content/docs/${page.path}`;
  const pageTitle = `${page.data.title} | ipa-forge`;
  const jsonLd = {
    "@context": "https://schema.org",
    "@type": "WebPage",
    name: pageTitle,
    description: page.data.description,
    url: `https://ipa-forge.nandan.fyi${page.url}`,
    isPartOf: { "@type": "WebSite", name: "ipa-forge", url: "https://ipa-forge.nandan.fyi" },
    author: { "@type": "Person", name: "Nandan Varma", url: "https://www.nandan.fyi" },
  };

  return (
    <DocsPage
      toc={page.data.toc}
      full={page.data.full}
      breadcrumb={{ enabled: true }}
      editOnGithub={{
        owner: "nandan-varma",
        repo: "ipa-forge",
        sha: "main",
        path: `docs/content/docs/${page.path}`,
      }}
    >
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
      />
      <DocsTitle>{page.data.title}</DocsTitle>
      <DocsDescription>{page.data.description}</DocsDescription>
      <div className="flex flex-row items-center gap-2 border-b pt-2 pb-6">
        <MarkdownCopyButton markdownUrl={markdownUrl} />
        <ViewOptionsPopover markdownUrl={markdownUrl} githubUrl={githubUrl} />
      </div>
      <DocsBody>
        <MDXContent components={getMDXComponents()} />
      </DocsBody>
    </DocsPage>
  );
}

export async function generateStaticParams() {
  return source.generateParams();
}

export async function generateMetadata(props: {
  params: Promise<{ slug?: string[] }>;
}): Promise<Metadata> {
  const params = await props.params;
  const page = source.getPage(params.slug);
  if (!page) notFound();

  const url = page.url;
  const title = `${page.data.title} | ipa-forge`;
  const image = {
    url: "/opengraph-image",
    width: 1200,
    height: 630,
    alt: "ipa-forge — data-driven iOS IPA patcher",
  };

  return {
    title: page.data.title,
    description: page.data.description,
    alternates: { canonical: url },
    openGraph: {
      title,
      description: page.data.description,
      url,
      type: "article",
      siteName: "ipa-forge",
      locale: "en_US",
      images: [image],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description: page.data.description,
      images: [image],
    },
  };
}
