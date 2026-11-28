import { sign } from "./sign.js";

const ATTEMPTS = 3;

async function post(env, message, raw) {
  const timestamp = String(Math.floor(Date.now() / 1000));
  const response = await fetch(env.INBOUND_URL, {
    method: "POST",
    headers: {
      "Content-Type": "message/rfc822",
      "X-Alta-Timestamp": timestamp,
      "X-Alta-Signature": await sign(env.INBOUND_SECRET, timestamp, raw),
      "X-Envelope-To": message.to,
    },
    body: raw,
  });
  // 4xx other than a timeout will not get better on a retry.
  return response.ok || (response.status >= 400 && response.status < 500 && response.status !== 408);
}

export default {
  async email(message, env) {
    const raw = new Uint8Array(await new Response(message.raw).arrayBuffer());
    // Gmail first: if the site is down or rejects the letter, the owner still has it.
    await message.forward(env.FORWARD_TO);
    for (let attempt = 1; attempt <= ATTEMPTS; attempt += 1) {
      try {
        if (await post(env, message, raw)) return;
      } catch (error) {
        console.error(`inbound post failed (attempt ${attempt}): ${error}`);
      }
      await new Promise((resolve) => setTimeout(resolve, 1000 * attempt));
    }
    console.error("inbound post gave up; the letter is only in Gmail");
  },
};
