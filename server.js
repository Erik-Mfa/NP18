// Serves public/index.html for Firebase App Hosting (Cloud Run gives the PORT).
const http = require("http");
const fs = require("fs");
const path = require("path");

const html = fs.readFileSync(path.join(__dirname, "public", "index.html"));

http.createServer((req, res) => {
  res.writeHead(200, { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache" });
  res.end(html);
}).listen(process.env.PORT || 8080);
