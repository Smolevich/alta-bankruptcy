import assert from "node:assert/strict";
import { test } from "node:test";

import { sign } from "../src/sign.js";

test("signature matches the backend's mail_inbound.signature", async () => {
  const raw = new TextEncoder().encode("Subject: hi\r\n\r\nПривет");
  assert.equal(
    await sign("test-secret", "1764370000", raw),
    "da4fbf01ba206a4deff78dd1f3e965464e99c064cc828190bd2a6560c725e649",
  );
});
