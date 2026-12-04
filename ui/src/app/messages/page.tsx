"use client";

import { MessageSquare, Plus, RefreshCw, Send } from "lucide-react";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";

import { PageLayout } from "@/components/layout/PageLayout";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import { createUuid } from "@/lib/uuid";

type Message = { id: string; direction: string; body: string; status: string; created: string };
type Thread = Omit<Message, "id"> & { peer: string };
type Inbox = {
  number: string;
  peer: string | null;
  outbound: boolean;
  blocked: boolean;
  threads: Thread[];
  messages: Message[];
  has_older: boolean;
};

const formatDate = (value: string) => new Date(value).toLocaleString(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});
const PHONE = /^\+[1-9][0-9]{7,14}$/;

export default function TextMessagesPage() {
  const { user, loading, getAccessToken } = useAuth();
  const [inbox, setInbox] = useState<Inbox>();
  const [selected, setSelected] = useState<string>();
  const [composing, setComposing] = useState(false);
  const [recipient, setRecipient] = useState("");
  const [body, setBody] = useState("");
  const [older, setOlder] = useState<Message[]>([]);
  const [hasOlder, setHasOlder] = useState<boolean>();
  const [error, setError] = useState<string>();
  const [sending, setSending] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const sendAttempt = useRef<string | undefined>(undefined);
  const version = useRef(0);

  const request = useCallback(async <T,>(path: string, init?: RequestInit): Promise<T> => {
    const token = await getAccessToken();
    if (!token) throw new Error("Sign in to Dograh");
    const result = await fetch(`/sms-api/${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
        ...init?.headers,
      },
    });
    const data = await result.json().catch(() => null);
    if (!result.ok) {
      throw new Error(typeof data?.detail === "string" ? data.detail : "Could not reach the SMS inbox");
    }
    return data;
  }, [getAccessToken]);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    const current = ++version.current;
    try {
      const query = selected ? `?peer=${encodeURIComponent(selected)}` : "";
      const data = await request<Inbox>(`inbox${query}`, { signal });
      if (!signal?.aborted && current === version.current) setInbox(data);
    } catch (cause) {
      if (!signal?.aborted && current === version.current) setError((cause as Error).message);
    }
  }, [request, selected]);

  useEffect(() => {
    if (loading || !user) return;
    const controller = new AbortController();
    void refresh(controller.signal);
    const timer = window.setInterval(() => void refresh(controller.signal), 8000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [loading, user, refresh]);

  const peer = selected ?? inbox?.peer;
  const messages = inbox?.peer === peer ? inbox?.messages ?? [] : [];
  const select = (number?: string) => {
    version.current++;
    setSelected(number);
    setComposing(!number);
    setRecipient("");
    setBody("");
    setOlder([]);
    setHasOlder(undefined);
    setError(undefined);
    sendAttempt.current = undefined;
  };

  async function loadOlder() {
    const first = older[0] ?? messages[0];
    if (!first || !peer) return;
    setLoadingOlder(true);
    try {
      const query = new URLSearchParams({ peer, before: first.created, before_id: first.id });
      const page = await request<Inbox>(`inbox?${query}`);
      setOlder((current) => [...page.messages, ...current]);
      setHasOlder(page.has_older);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setLoadingOlder(false);
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const destination = composing ? recipient.trim() : peer;
    if (sending || !destination || !PHONE.test(destination) || !body.trim()) return;
    const attempt = sendAttempt.current ?? createUuid();
    sendAttempt.current = attempt;
    setSending(true);
    setError(undefined);
    try {
      const result = await request<{ status: string }>("send", {
        method: "POST",
        body: JSON.stringify({ peer: destination, body, request_id: attempt }),
      });
      select(destination);
      if (["unknown", "sending"].includes(result.status)) {
        setError("Delivery is unconfirmed. Check the conversation before sending again.");
      } else if (result.status === "rejected") {
        setError("Telnyx rejected this message. Check the number and messaging registration.");
      }
      if (destination === selected) void refresh();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setSending(false);
    }
  }

  return (
    <PageLayout
      title="Text Messages"
      description={inbox?.number}
      actions={<>
        <Button variant="outline" size="icon" aria-label="Refresh messages" onClick={() => void refresh()} disabled={!user}>
          <RefreshCw className="size-4" />
        </Button>
        <Button onClick={() => select()} disabled={!inbox?.outbound || sending || loadingOlder}><Plus className="mr-2 size-4" /> New text</Button>
      </>}
    >
      {error && <p role="alert" className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">{error}</p>}
      {inbox && !inbox.outbound && (
        <p className="rounded-md border bg-muted/50 p-3 text-sm">Incoming texts are enabled. Sending is awaiting Telnyx 10DLC activation.</p>
      )}
      <div className="grid overflow-hidden rounded-xl border bg-card md:grid-cols-[minmax(13rem,18rem)_1fr]">
        <aside aria-label="Conversations" className="max-h-[32rem] overflow-auto border-b md:border-b-0 md:border-r">
          <h2 className="border-b px-4 py-3 text-sm font-semibold">Conversations</h2>
          {inbox?.threads.map((thread) => (
            <button
              key={thread.peer}
              aria-current={!composing && peer === thread.peer ? "true" : undefined}
              disabled={sending || loadingOlder}
              onClick={() => select(thread.peer)}
              className={cn("block w-full border-b px-4 py-3 text-left hover:bg-muted", !composing && peer === thread.peer && "bg-muted")}
            >
              <span className="block text-sm font-medium">{thread.peer}</span>
              <span className="block truncate text-xs text-muted-foreground">{thread.body}</span>
            </button>
          ))}
          {inbox?.threads.length === 0 && <p className="p-4 text-sm text-muted-foreground">No conversations yet.</p>}
        </aside>
        <section className="flex min-h-[27rem] min-w-0 flex-col">
          {composing || peer ? <>
            <h2 className="border-b px-4 py-3 text-sm font-semibold">{composing ? "New text" : peer}</h2>
            <div className="max-h-[32rem] flex-1 space-y-3 overflow-auto p-4">
              {!composing && (hasOlder ?? inbox?.has_older) && (
                <Button variant="outline" size="sm" onClick={() => void loadOlder()} disabled={loadingOlder}>Load earlier texts</Button>
              )}
              {!composing && [...older, ...messages].map((message) => (
                <div key={message.id} className={cn("max-w-[85%] rounded-lg px-3 py-2 text-sm", message.direction === "outbound" ? "ml-auto w-fit bg-primary/15" : "mr-auto w-fit bg-muted")}>
                  <p className="whitespace-pre-wrap break-words">{message.body}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{formatDate(message.created)}{message.direction === "outbound" && ` · ${message.status}`}</p>
                </div>
              ))}
            </div>
            {inbox?.outbound && !(inbox.peer === peer && inbox.blocked && !composing) && (
              <form onSubmit={send} className="space-y-2 border-t p-4">
                {composing && <Input aria-label="Recipient phone number" disabled={sending} type="tel" value={recipient} placeholder="+14235550123" onChange={(event) => { setRecipient(event.target.value); sendAttempt.current = undefined; }} required />}
                <Textarea aria-label="Text message" disabled={sending} value={body} placeholder="Write a text…" maxLength={1600} onChange={(event) => { setBody(event.target.value); sendAttempt.current = undefined; }} required />
                <div className="flex justify-end">
                  <Button type="submit" disabled={sending || !body.trim() || (composing && !PHONE.test(recipient.trim()))}><Send className="mr-2 size-4" />{sending ? "Sending…" : "Send text"}</Button>
                </div>
              </form>
            )}
            {!composing && inbox?.peer === peer && inbox?.blocked && <p className="border-t p-4 text-sm text-muted-foreground">This recipient opted out of texts.</p>}
          </> : (
            <div className="m-auto p-6 text-center text-sm text-muted-foreground">
              <MessageSquare className="mx-auto mb-3 size-6" />
              {inbox ? "Texts to the Nowah number appear here." : error ? "Inbox unavailable." : "Loading messages…"}
            </div>
          )}
        </section>
      </div>
    </PageLayout>
  );
}
