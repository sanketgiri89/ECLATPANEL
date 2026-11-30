---
title: SEO studio
category: Websites
summary: Audit a website like a search engine, fix what it finds, publish robots.txt, sitemaps and verification files, and watch response times.
tags: seo, audit, crawl, robots.txt, sitemap, google search console, bing, yandex, indexnow, canonical, www, https, 404, security headers, gzip, brotli, webp, open graph, twitter card, readability, keyword, ttfb, uptime
related: site-tools, ssl, websites
order: 14
---
Open **SEO studio** in the menu (or **Websites > Manage > SEO**) and pick a website.

## Audit

**Run SEO audit** crawls the site from its homepage, like a search engine does:

- It stays on the site's own address, follows `robots.txt`, and stops after the page limit you chose (200 by default).
- For each page it checks the title, meta description, canonical URL, H1, robots / noindex, hreflang, Open Graph and Twitter cards, structured data (JSON-LD), images without alt text, image sizes, mixed content, word count, page weight and response time (TTFB).
- It checks every internal link, up to 150 external links and the site's images, CSS and JS for errors and redirect chains.
- For the whole site it checks HTTPS, the http to https redirect, www / non-www, compression, browser cache headers, HSTS, robots.txt and the sitemap.

You get a **score from 0 to 100** and a list of issues sorted by importance: **Critical** (fix first), **Warning** and **Notice**. Open an issue to see the affected pages and **how to fix it** in plain English. Click a page in the pages table to see everything found on it.

Reports are kept (the last 30 per site) so you can follow the score over time. **Pages CSV** and **Issues CSV** download the results for a spreadsheet.

## Tools

Every tool that changes the web server configuration is tested first and rolled back if nginx rejects it.

- **Canonical host**: force HTTPS and choose `www` or no `www`, so search engines see one site instead of two. The other address must be an alias of the site.
- **robots.txt**: edit it with templates (WordPress, online shop, block AI crawlers, staging) and a validator.
- **Sitemap**: build `sitemap.xml` from the latest crawl, or use WordPress' built-in `wp-sitemap.xml`. Tick **Regenerate every day** to keep it fresh. robots.txt gets a `Sitemap:` line automatically.
- **Search engine verification**: publish the HTML file from Google Search Console or Yandex, or `BingSiteAuth.xml`. You can also paste the meta-tag value; for Google it is added to every HTML page.
- **IndexNow**: create a key, then tell Bing, Yandex, Seznam and Naver about changed pages (pages that changed between the last two audits), all crawled pages or a list of URLs.
- **Custom error pages**: friendly 404 and 500 / 502 / 503 pages, stored in `/eclat-errors/` of the web root.
- **Security headers**: X-Content-Type-Options, X-Frame-Options, Referrer-Policy, Permissions-Policy and HSTS (1 year, 2 years with preload, or off).
- **Compression and browser cache**: gzip, brotli (when the server has the nginx brotli module) and how long browsers keep images, CSS and JS.
- **Images to WebP**: **Estimate** shows how much space you would save; **Convert** writes a `.webp` copy next to every JPG and PNG (originals stay). Turn on **Serve the .webp copy automatically** and browsers that support WebP get the smaller file at the same address.

## Preview

Shows how a page looks as a **Google result** and as a **Facebook / LinkedIn / WhatsApp** and **X** card, with warnings for a missing or too long title, description or image.

## Content

For any page: **Flesch reading ease** (60-70 is plain English), words per sentence, reading time, the most used words and phrases, the **heading outline** (with skipped levels flagged) and, if you enter a **focus keyword**, its density and whether it appears in the title, description, H1, URL and first paragraph. Everything runs on the server; no external service is used.

## Speed

Every hour the panel measures the homepage from the server: **DNS, connect, TLS, time to first byte and total time**, plus up / down. The chart shows the last day up to the last 30 days. Good TTFB is under 200 ms; above 800 ms visitors and search engines notice. **Measure now** takes a sample immediately.

> **Note:** these are server-side timings. They do not include how long the browser needs to draw the page, so they are not full Core Web Vitals. Use Google PageSpeed Insights for those.

> **Tip:** fix the Critical issues first, then run the audit again. Most sites gain 20-30 points by fixing titles, descriptions, broken links and turning on compression.
