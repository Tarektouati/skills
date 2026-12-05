import jwt from "jsonwebtoken";

const SECRET = process.env.SESSION_SECRET;

// Verifies the bearer token's signature and expiry. There is no server-side
// session store, so a token stays valid until it expires.
export function verifySession(header) {
  if (!header?.startsWith("Bearer ")) return null;
  try {
    const claims = jwt.verify(header.slice(7), SECRET);
    return { userId: claims.sub };
  } catch {
    return null;
  }
}
