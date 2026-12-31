// One HTTPS origin for the local stack: photos go to MinIO, everything else to
// the API. HTTPS because the session cookie is Secure and the iOS app won't
// send it otherwise. The Host header is passed through untouched: photo links
// are signed for it. Started by scripts/dev-stack.sh.
import fs from "node:fs";
import http from "node:http";
import https from "node:https";

const { API_PORT, S3_PORT, PORT, CERT_DIR } = process.env;
const BUCKET = "/indiedex-dev/";

https
  .createServer(
    { cert: fs.readFileSync(`${CERT_DIR}/dev.crt`), key: fs.readFileSync(`${CERT_DIR}/dev.key`) },
    (req, res) => {
      const port = req.url.startsWith(BUCKET) ? S3_PORT : API_PORT;
      const upstream = http.request(
        { host: "127.0.0.1", port, method: req.method, path: req.url, headers: req.headers },
        (reply) => {
          res.writeHead(reply.statusCode, reply.headers);
          reply.pipe(res);
        },
      );
      upstream.on("error", (err) => {
        if (!res.headersSent) res.writeHead(502);
        res.end(`dev proxy: ${err.message}`);
      });
      req.pipe(upstream);
    },
  )
  .listen(Number(PORT), "127.0.0.1");
