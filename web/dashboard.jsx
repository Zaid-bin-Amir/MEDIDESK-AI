import React, { useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

function Dashboard() {
  const [key, setKey] = useState("");
  const [draft, setDraft] = useState("");
  const [sessions, setSessions] = useState([]);
  const [appointments, setAppointments] = useState([]);
  const [selected, setSelected] = useState(null);
  const [messages, setMessages] = useState([]);
  const [text, setText] = useState("");
  const [error, setError] = useState("");

  const api = useCallback(async (path, body) => {
    const response = await fetch("/api/v1" + path, {
      method: body === undefined ? "GET" : "POST",
      headers: { "x-api-key": key, "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!response.ok) throw new Error(response.status === 401 ? "Wrong staff key" : `Error ${response.status}`);
    return response.json();
  }, [key]);

  const refresh = useCallback(async () => {
    if (!key) return;
    try {
      setSessions((await api("/staff/sessions")).sessions);
      setAppointments((await api("/staff/appointments")).appointments);
      if (selected) setMessages((await api(`/staff/sessions/${selected}/messages`)).messages);
      setError("");
    } catch (e) { setError(e.message); }
  }, [api, key, selected]);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 4000);
    return () => clearInterval(timer);
  }, [refresh]);

  async function act(action, body) {
    try { await api(`/staff/sessions/${selected}/${action}`, body); setText(""); await refresh(); }
    catch (e) { setError(e.message); }
  }

  if (!key) {
    return (
      <form className="panel login" onSubmit={(e) => { e.preventDefault(); setKey(draft.trim()); }}>
        <h1>Front desk</h1>
        <input type="password" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Staff API key" />
        <button>Open dashboard</button>
      </form>
    );
  }

  return (
    <main>
      <h1>Front desk</h1>
      {error && <p className="error">{error} <button onClick={() => setKey("")}>Change key</button></p>}
      <section className="panel">
        <h2>Conversations</h2>
        {sessions.map((s) => (
          <button key={s.id} onClick={() => { setSelected(s.id); setMessages([]); }}
                  className={`row ${s.reason === "emergency" ? "urgent" : ""} ${selected === s.id ? "active" : ""}`}>
            {s.reason === "emergency" ? "EMERGENCY - " : ""}{s.channel} {s.phone || s.id.slice(0, 8)} - {s.state}
          </button>
        ))}
        {!sessions.length && <p>No conversations yet.</p>}
      </section>
      {selected && (
        <section className="panel">
          <h2>Transcript</h2>
          <div className="list">{messages.map((m) => <p key={m.id} className={m.sender} dir="auto">{m.body}</p>)}</div>
          <form onSubmit={(e) => { e.preventDefault(); if (text.trim()) act("reply", { text }); }}>
            <input value={text} onChange={(e) => setText(e.target.value)} dir="auto" placeholder="Reply to patient" />
            <button>Send</button>
            <button type="button" onClick={() => act("release", {})}>Return to AI</button>
          </form>
        </section>
      )}
      <section className="panel">
        <h2>Upcoming appointments</h2>
        {appointments.map((a) => (
          <p key={a.ref}>{a.start_local} - {a.doctor} ({a.branch_id}) - {a.patient_name}, {a.phone},
            ID ***{a.id_last4} - <strong>{a.status}</strong> - {a.ref}</p>
        ))}
        {!appointments.length && <p>No appointments yet.</p>}
      </section>
    </main>
  );
}

createRoot(document.getElementById("root")).render(<Dashboard />);
