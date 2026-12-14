// Serve only public site files. Keep the local business reports outside the preview.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const root = new URL("../", import.meta.url);
const types = {
  ".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript",
  ".webp": "image/webp", ".avif": "image/avif", ".svg": "image/svg+xml",
  ".jpg": "image/jpeg", ".png": "image/png", ".woff2": "font/woff2",
  ".xml": "application/xml", ".txt": "text/plain; charset=utf-8"
};
const port = Number(process.env.PORT || 4173);
createServer(async (req, res) => {
  const { pathname, search } = new URL(req.url, "http://localhost");
  if (/^\/[a-z0-9-]+\.html$/.test(pathname)) {
    res.writeHead(301, { Location: (pathname === "/index.html" ? "/" : pathname.slice(0, -5)) + search }).end();
    return;
  }
  const route = pathname === "/" ? "/index" : pathname;
  const file = route.slice(1) + (extname(route) ? "" : ".html");
  if (/^(?:[a-z0-9-]+\.(?:html|css|js)|(?:robots|indexnow|llms)\.txt|sitemap\.xml|(?:img\/(?:art\/)?|fonts\/|vendor\/)[\w.-]+\.(?:webp|avif|svg|png|jpg|woff2|js))$/.test(file)) {
    try {
      let body = await readFile(fileURLToPath(new URL(file, root)));
      const type = types[extname(file)];
      if (type.startsWith("text/") && req.headers["accept-encoding"]?.includes("gzip")) {
        body = gzipSync(body);
        res.setHeader("Content-Encoding", "gzip");
        res.setHeader("Vary", "Accept-Encoding");
      }
      res.writeHead(200, { "Content-Type": type, "Content-Length": body.length, "Cache-Control":"no-cache" }).end(body);
      return;
    } catch { /* Missing public asset. */ }
  }
  res.writeHead(404).end();
}).listen(port, "127.0.0.1", () => console.log("Preview http://127.0.0.1:" + port));
