// iMessage <-> OpenPoke bridge over Photon Spectrum.
//
// Inbound: a text from the owner's phone is posted to the OpenPoke server as a chat message.
// Outbound: everything OpenPoke tells the user (replies, finished jobs, email alerts, reminders) is
// relayed back as an iMessage. OpenPoke answers asynchronously, so replies are read from its chat
// history rather than from the send call.
//
// Env (.env, gitignored): PROJECT_ID, PROJECT_SECRET (Photon project), OPENPOKE_OWNER (the owner's phone,
// E.164: the only sender the assistant serves), OPENPOKE_URL (default http://127.0.0.1:8001).
import { Spectrum, type Space } from "spectrum-ts";
import { imessage } from "@spectrum-ts/imessage";
import { bubbles, plain } from "./format.js";

const OPENPOKE_URL = (process.env.OPENPOKE_URL ?? "http://127.0.0.1:8001").replace(/\/$/, "");
const OWNER = (process.env.OPENPOKE_OWNER ?? "").trim();
const POLL_MS = 1500;
const TYPING_MS = 90_000; // show "typing…" until OpenPoke answers, at most this long

function need(name: string): string {
  const value = process.env[name];
  if (!value) {
    console.error(`[bridge] ${name} is not set in .env; see README.md`);
    process.exit(1);
  }
  return value;
}

type ChatMessage = { role: string; content: string; timestamp?: string | null };

async function history(): Promise<ChatMessage[]> {
  const res = await fetch(`${OPENPOKE_URL}/api/v1/chat/history`);
  if (!res.ok) throw new Error(`history ${res.status}`);
  const body = (await res.json()) as { messages?: ChatMessage[] };
  return body.messages ?? [];
}

async function toOpenPoke(text: string): Promise<void> {
  const res = await fetch(`${OPENPOKE_URL}/api/v1/chat/send`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages: [{ role: "user", content: text }] }),
  });
  if (!res.ok && res.status !== 202) throw new Error(`send ${res.status}`);
}

const projectId = need("PROJECT_ID");
const projectSecret = need("PROJECT_SECRET");
need("OPENPOKE_OWNER");

const app = await Spectrum({ projectId, projectSecret, providers: [imessage.config()] });
console.log(`[bridge] connected to Photon; serving one owner; OpenPoke at ${OPENPOKE_URL}`);

// The owner's conversation: the one they last texted from, or a new DM when OpenPoke speaks first.
let ownerSpace: Space | undefined;
async function space(): Promise<Space> {
  ownerSpace ??= (await imessage(app).space.create(OWNER)) as unknown as Space;
  return ownerSpace;
}

// "typing…" lasts until the next reply goes out (or TYPING_MS passes).
let replied: (() => void) | undefined;
function nextReply(): Promise<void> {
  return new Promise((resolve) => {
    const done = () => { clearTimeout(timer); resolve(); };
    const timer = setTimeout(done, TYPING_MS);
    const previous = replied;
    replied = () => { previous?.(); done(); };
  });
}

// Outbound: relay every new assistant message. Start after what's already there, so nothing old is resent.
let seen = -1;
async function relay(): Promise<void> {
  try {
    const assistant = (await history()).filter((m) => m.role === "assistant" && m.content.trim());
    if (seen < 0 || assistant.length < seen) {
      seen = assistant.length; // first look, or the chat was cleared
      return;
    }
    for (const m of assistant.slice(seen)) {
      const parts = bubbles(plain(m.content));
      for (const part of parts) await (await space()).send(part);
      seen += 1;
      replied?.();
      replied = undefined;
      console.log(`[bridge] sent a reply (${m.content.length} chars, ${parts.length} message${parts.length > 1 ? "s" : ""})`);
    }
  } catch (err) {
    console.warn(`[bridge] relay: ${(err as Error).message}`);
  }
}
const poller = setInterval(relay, POLL_MS);
await relay();

// Inbound: hand the owner's texts to OpenPoke.
for await (const [inbound, message] of app.messages) {
  try {
    const from = message.sender?.id ?? "";
    if (from !== OWNER) {
      // only the last 4 characters, enough to spot an iPhone sending from an Apple ID email instead of the number
      console.log(`[bridge] ignored a message from someone other than the owner (…${from.slice(-4)})`);
      continue;
    }
    if (message.content.type !== "text") {
      await inbound.send("I can only read text messages for now.");
      continue;
    }
    ownerSpace = inbound;
    console.log(`[bridge] received a text (${message.content.text.length} chars)`);
    message.read().catch(() => {}); // read receipt
    inbound.responding(nextReply).catch(() => {}); // "typing…" while OpenPoke works
    try {
      await toOpenPoke(message.content.text);
    } catch (err) {
      console.warn(`[bridge] OpenPoke unreachable: ${(err as Error).message}`);
      await inbound.send(
        `Photon Spectrum is connected. You said: ${message.content.text}\n(The assistant server isn't reachable right now.)`,
      );
    }
  } catch (err) {
    console.error(`[bridge] could not handle a message: ${(err as Error).message}`);
  }
}

clearInterval(poller);
await app.stop();
