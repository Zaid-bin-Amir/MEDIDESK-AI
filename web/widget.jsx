import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";

// Set data-api on the script tag when the widget is embedded on another site.
const API = (document.currentScript?.dataset.api || "") + "/api/v1/chat";

async function call(path, body) {
  const response = await fetch(API + path, body === undefined ? undefined : {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function Widget() {
  const [messages, setMessages] = useState([]);
  const [options, setOptions] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [lang, setLang] = useState(navigator.language.startsWith("ar") ? "ar" : "en");
  const session = useRef(null);
  const lastId = useRef(0);
  const end = useRef(null);
  const rtl = lang === "ar";

  const add = (who, text) => setMessages((list) => [...list, { who, text }]);

  useEffect(() => {
    const timer = setInterval(async () => {
      if (!session.current) return;
      try {
        const data = await call(`/${session.current}/messages?after=${lastId.current}`);
        data.messages.forEach((m) => {
          if (m.id > lastId.current) { lastId.current = m.id; add("staff", m.body); }
        });
      } catch { /* try again on the next tick */ }
    }, 4000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [messages]);

  async function send(text, label) {
    if (!text.trim() || busy) return;
    setBusy(true); setInput(""); setOptions([]);
    add("me", label || text);
    if (/[\u0600-\u06FF]/.test(text)) setLang("ar");
    else if (/[A-Za-z]{2,}/.test(text)) setLang("en");
    try {
      if (!session.current) session.current = (await call("/session", {})).session_id;
      const data = await call("/message", { session_id: session.current, text });
      data.replies.forEach((r) => add("bot", r.text));
      setOptions(data.replies.at(-1)?.options || []);
    } catch {
      add("bot", rtl ? "تعذر الاتصال، حاول مرة أخرى." : "Connection problem, please try again.");
    } finally { setBusy(false); }
  }

  return (
    <div className="chat" dir={rtl ? "rtl" : "ltr"}>
      <header>
        <strong>{rtl ? "مساعد العيادة" : "Clinic Assistant"}</strong>
        <button onClick={() => setLang(rtl ? "en" : "ar")}>{rtl ? "English" : "العربية"}</button>
      </header>
      <div className="list">
        <p className="bot">{rtl ? "أهلاً! كيف أقدر أساعدك؟" : "Hello! How can I help you?"}</p>
        {messages.map((m, i) => <p key={i} className={m.who} dir="auto">{m.text}</p>)}
        <div ref={end} />
      </div>
      <div className="options">
        {(options.length ? options : messages.length ? [] : [rtl ? "حجز موعد" : "Book appointment"]).map((o, i) => (
          <button key={o} onClick={() => send(options.length ? String(i + 1) : o, o)}>{o}</button>
        ))}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); send(input); }}>
        <input value={input} onChange={(e) => setInput(e.target.value)} dir="auto" maxLength={1000}
               aria-label="Message" placeholder={rtl ? "اكتب رسالتك" : "Type your message"} />
        <button disabled={busy}>{rtl ? "إرسال" : "Send"}</button>
      </form>
    </div>
  );
}

let root = document.getElementById("codecelix-chat");
if (!root) { root = document.body.appendChild(document.createElement("div")); root.id = "codecelix-chat"; }
createRoot(root).render(<Widget />);
