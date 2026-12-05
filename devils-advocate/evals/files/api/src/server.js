import http from "node:http";
import { verifySession } from "./session.js";
import { allowRequest } from "./rateLimit.js";

const server = http.createServer((req, res) => {
  const session = verifySession(req.headers.authorization);
  if (!session) {
    res.writeHead(401).end();
    return;
  }
  if (!allowRequest(session.userId)) {
    res.writeHead(429).end();
    return;
  }
  res.writeHead(200, { "content-type": "application/json" });
  res.end(JSON.stringify({ orders: [], user: session.userId }));
});

server.listen(process.env.PORT ?? 3000);
