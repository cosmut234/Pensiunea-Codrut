import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const pages = [
  "index.html",
  "en.html",
  "tarife-cazare-moieciu.html",
  "atractii.html",
  "ciubar.html",
  "family.html",
  "moieciuvsbran.html",
  "trasee.html",
  "weekend.html",
  "intrebari-frecvente.html",
  "bucatarie-si-gratar.html",
  "iarna-in-moieciu.html",
  "drum-bucuresti-moieciu.html",
  "gdpr.html",
  "cazare-moieciu-cu-ciubar.html",
  "cazare-familii-moieciu.html",
  "inchiriere-integrala-pensiune-moieciu.html",
];
const errors = [];
const sources = new Map(pages.map((page) => [page, readFileSync(resolve(root, page), "utf8")]));
const sitemap = readFileSync(resolve(root, "sitemap.xml"), "utf8");
const imageMap = new Map([...sitemap.matchAll(/<url>\s*<loc>([^<]+)<\/loc>([\s\S]*?)<\/url>/g)]
  .map(([, url, entry]) => [url, [...entry.matchAll(/<image:loc>([^<]+)<\/image:loc>/g)].map(match => match[1])]));
if (!sitemap.includes('xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"')) {
  errors.push("sitemap.xml: missing Google image sitemap namespace");
}
const taxId = "22104797";
const titles = new Set();
const descriptions = new Set();

const count = (source, pattern) => (source.match(pattern) || []).length;

for (const page of pages) {
  const html = sources.get(page);
  const title = html.match(/<title>([^<]+)<\/title>/i)?.[1]?.trim();
  const description = html.match(/<meta name="description" content="([^"]+)"/i)?.[1]?.trim();
  if (!title || titles.has(title)) errors.push(`${page}: missing or duplicate page title`);
  if (!description || descriptions.has(description)) errors.push(`${page}: missing or duplicate description`);
  titles.add(title);
  descriptions.add(description);
  const footer = html.match(/<footer\b[^>]*>([\s\S]*?)<\/footer>/i)?.[1];
  if (!footer?.includes(`CUI ${taxId}`)) errors.push(`${page}: check the business tax ID in the footer`);
  if (page === "gdpr.html" && !html.replace(/<[^>]+>/g, "").includes(`(CUI) ${taxId}`)) {
    errors.push(`${page}: check the privacy policy tax ID`);
  }
  const canonical = "https://pensiuneacodrut.com/" + (page === "index.html" ? "" : page.slice(0, -5));
  if (!html.includes(`rel="canonical" href="${canonical}"`)) errors.push(`${page}: unexpected canonical URL`);
  const noindex = /<meta\b[^>]*name="robots"[^>]*content="[^"]*noindex/i.test(html);
  if (noindex !== (page === "gdpr.html") || noindex === sitemap.includes(`<loc>${canonical}</loc>`)) {
    errors.push(`${page}: check indexing policy and sitemap membership`);
  }

  const photos = imageMap.get(canonical) || [];
  if (!noindex && (!photos.length || new Set(photos).size !== photos.length)) {
    errors.push(page + ": check missing or duplicate sitemap images");
  }
  for (const photo of photos) {
    const file = photo.replace("https://pensiuneacodrut.com/", "");
    if (!file.startsWith("img/") || !html.includes('<img src="' + file + '"')) {
      errors.push(page + ": sitemap must reference a photo on this page: " + photo);
    }
  }

  for (const [label, pattern] of [
    ["<head>", /<head(?:\s[^>]*)?>/gi],
    ["<body>", /<body(?:\s[^>]*)?>/gi],
    ["<h1>", /<h1(?:\s[^>]*)?>/gi],
    ["canonical", /<link\s[^>]*rel=["']canonical["'][^>]*>/gi],
  ]) {
    const matches = count(html, pattern);
    if (matches !== 1) errors.push(`${page}: expected one ${label}, found ${matches}`);
  }

  const jsonLdBlocks = [...html.matchAll(/<script\s+type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi)];
  for (const [, rawJson] of jsonLdBlocks) {
    try {
      const graph = JSON.parse(rawJson)["@graph"] || [];
      for (const webPage of graph.filter(node => node["@type"] === "WebPage")) {
        const image = webPage.primaryImageOfPage?.url;
        if (!noindex && (!photos.includes(image) || !html.includes('property="og:image" content="' + image + '"'))) {
          errors.push(page + ": check the main photo in structured data, Open Graph and the sitemap");
        }
      }
      for (const business of graph.filter(node => node["@type"] === "LodgingBusiness")) {
        if (business.taxID !== taxId) errors.push(`${page}: check the LodgingBusiness taxID`);
        if (business.checkinTime !== "15:00:00" || business.checkoutTime !== "11:00:00" ||
            !business.petsAllowed || business.paymentAccepted?.length !== 3) {
          errors.push(`${page}: check the stay and payment policies`);
        }
        for (const [room, rate] of [["double", "tarif-dubla"], ["family", "tarif-familie"]]) {
          const roomId = "https://pensiuneacodrut.com/#" + room;
          const offer = business.makesOffer?.find(item => item.itemOffered?.["@id"] === roomId);
          const row = sources.get("tarife-cazare-moieciu.html").split('<td id="' + rate + '">')[1];
          if (!business.containsPlace?.some(item => item["@id"] === roomId) ||
              offer?.priceSpecification?.priceCurrency !== "RON" ||
              offer.priceSpecification.minPrice !== Number(row?.split("<")[0])) {
            errors.push(`${page}: check the room and starting price for ${room}`);
          }
        }
      }
      if (page === "intrebari-frecvente.html") {
        const questions = graph.find(node => node["@type"] === "FAQPage")?.mainEntity || [];
        const visible = [...html.matchAll(/<details><summary>(.*?)<\/summary><p>(.*?)<\/p><\/details>/g)];
        if (visible.length < 25 || visible.length !== questions.length ||
            visible.some(([, q, a], i) => questions[i]?.name !== q ||
              questions[i]?.acceptedAnswer?.text !== a.replace(/<[^>]+>/g, "").replaceAll("&amp;", "&"))) {
          errors.push(`${page}: FAQPage must match the questions and answers shown to guests`);
        }
      }
      for (const article of graph.filter(node => node["@type"] === "BlogPosting")) {
        const trailId = article.mainEntityOfPage?.breadcrumb?.["@id"];
        if (article.breadcrumb || !trailId || !graph.some(node => node["@type"] === "BreadcrumbList" && node["@id"] === trailId)) {
          errors.push(`${page}: the article's WebPage must reference its breadcrumb list`);
        }
      }
    } catch (error) {
      errors.push(`${page}: invalid JSON-LD (${error.message})`);
    }
  }

  const refs = [...html.matchAll(/(?:src|href)=(["'])(.*?)\1/gi)].map((match) => match[2]);
  for (const [, candidates] of html.matchAll(/\b(?:image)?srcset="([^"]+)"/gi)) {
    for (const candidate of candidates.split(",")) refs.push(candidate.trim().split(/\s+/)[0]);
  }
  for (const ref of refs) {
    if (/^(?:mailto:|tel:|data:)/i.test(ref)) continue;
    let url;
    let cleanRef;
    let fragment;
    try {
      url = new URL(ref.replace(/&amp;/g, "&"), `https://pensiuneacodrut.com/${page}`);
      if (url.origin !== "https://pensiuneacodrut.com") continue;
      cleanRef = decodeURIComponent(url.pathname).replace(/^\//, "");
      fragment = decodeURIComponent(url.hash.slice(1));
    } catch {
      errors.push(`${page}: invalid URL encoding in ${ref}`);
      continue;
    }
    if (!cleanRef) cleanRef = "index.html";
    if (!/\.[a-z0-9]+$/i.test(cleanRef)) cleanRef += ".html";
    const target = resolve(root, cleanRef);
    if (!existsSync(target)) {
      errors.push(`${page}: missing local route or file ${cleanRef}`);
      continue;
    }
    if (fragment && cleanRef.endsWith(".html")) {
      const targetHtml = sources.get(cleanRef) || readFileSync(target, "utf8");
      const ids = new Set([...targetHtml.matchAll(/\sid=(["'])(.*?)\1/gi)].map((match) => match[2]));
      if (!ids.has(fragment)) errors.push(`${page}: missing fragment #${fragment} in ${cleanRef}`);
    }
  }

  if (/<form\b/i.test(html)) errors.push(`${page}: contact must use direct links without a form`);
  if (!/href=(["'])tel:\+40742599860\1/i.test(html)) errors.push(`${page}: missing direct telephone link`);
  if (!/href=(["'])https:\/\/wa\.me\/40742599860(?:\?[^"']*)?\1/i.test(html)) errors.push(`${page}: missing direct WhatsApp link`);
  const mobileActions = html.match(/<(?:div|nav|aside)\b[^>]*class=(["'])[^"']*\bmobile-actions\b[^"']*\1[^>]*>([\s\S]*?)<\/(?:div|nav|aside)>/i)?.[2];
  if (!mobileActions) {
    errors.push(`${page}: missing mobile contact actions`);
  } else {
    if (!/href=(["'])https:\/\/wa\.me\/40742599860(?:\?[^"']*)?\1/i.test(mobileActions)) errors.push(`${page}: mobile WhatsApp must open a direct link`);
    if (!/href=(["'])tel:\+40742599860\1/i.test(mobileActions)) errors.push(`${page}: mobile actions need a direct telephone link`);
  }
  const analyticsScript = html.search(/<script\b[^>]*\bsrc=(["'])\/?analytics\.js(?:\?[^"']*)?\1/i);
  const siteScript = html.search(/<script\b[^>]*\bsrc=(["'])\/?site\.js(?:\?[^"']*)?\1/i);
  if (analyticsScript < 0 || siteScript < analyticsScript) errors.push(`${page}: load analytics.js before site.js`);

  for (const forbidden of ["cdn.tailwindcss.com", "images.unsplash.com", "munti.webp", 'href="#"']) {
    if (html.includes(forbidden)) errors.push(`${page}: forbidden reference ${forbidden}`);
  }
}

for (const localizedHome of ["index.html", "en.html"]) {
  const html = readFileSync(resolve(root, localizedHome), "utf8");
  for (const hreflang of ["ro-RO", "en", "x-default"]) {
    const pattern = new RegExp(`<link\\s+[^>]*rel=["']alternate["'][^>]*hreflang=["']${hreflang}["'][^>]*>`, "i");
    if (!pattern.test(html)) errors.push(`${localizedHome}: missing hreflang ${hreflang}`);
  }
}

const rates = sources.get("tarife-cazare-moieciu.html");
for (const [room, id] of [["double", "tarif-dubla"], ["family", "tarif-familie"]]) {
  const card = sources.get("index.html").split('<article id="' + room + '"')[1]?.split("</article>")[0];
  const price = Number(card?.match(/<strong>(\d+) lei<\/strong>/)?.[1]);
  const row = rates.split('<td id="' + id + '">')[1]?.split("</tr>")[0];
  if (!price || row !== [price, price * 2, price * 3].join("</td><td>") + "</td>") {
    errors.push('tarife-cazare-moieciu.html: check the 1–3 night prices for ' + room + ' against the home page');
  }
}

if (count(sitemap, /<loc>/g) !== pages.length - 1) errors.push("sitemap.xml: expected one canonical URL per indexable page");

const redirects = readFileSync(resolve(root, "_redirects"), "utf8")
  .split(/\r?\n/)
  .filter((line) => line.trim() && !line.trim().startsWith("#"));
const postcards = [...sources.get("index.html").matchAll(/href="img\/art\/(vedere-[a-z-]+)\.webp" data-postcard/g)]
  .map(([, slug]) => slug);
if (new Set(postcards).size !== 6) errors.push("Expected six distinct postcards");
for (const slug of postcards) {
  const file = slug + ".html";
  const html = readFileSync(resolve(root, file), "utf8");
  const url = "https://pensiuneacodrut.com/" + slug;
  const preview = "img/art/" + slug + ".jpg";
  if (!html.includes(`property="og:url" content="${url}"`) ||
      !html.includes(`property="og:image" content="https://pensiuneacodrut.com/${preview}"`) ||
      !existsSync(resolve(root, preview)) || !html.includes(`src="img/art/${slug}.webp"`)) {
    errors.push(file + ": check the shared URL, preview and postcard image");
  }
  if (!html.includes('name="robots" content="noindex,follow"') || imageMap.has(url)) {
    errors.push(file + ": keep shared cards outside the search index and sitemap");
  }
}
for (const page of [...pages, ...postcards.map(slug => slug + ".html")]) {
  if (!["index.html", "en.html"].includes(page)) {
    const html = sources.get(page) || readFileSync(resolve(root, page), "utf8");
    if (!/<a class="button [^"]*back-home" href="\/">Înapoi la pagina principală<\/a>/.test(html)) {
      errors.push(`${page}: missing home button`);
    }
  }
  const destination = page === "index.html" ? "/" : "/" + page.slice(0, -5);
  if (!redirects.some(line => line.trim().split(/\s+/).join(" ") === `/${page} ${destination} 301!`)) {
    errors.push(`${page}: missing permanent redirect to ${destination}`);
  }
}

if (errors.length) {
  console.error(errors.join("\n"));
  process.exit(1);
}

console.log(`Site verificat: ${pages.length} pagini și ${postcards.length} vederi, JSON-LD, sitemap cu fotografii, resurse, ancore și linkuri directe de contact.`);
