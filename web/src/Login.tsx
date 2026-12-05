import { useState } from "react";
import { supabase } from "./api";

export default function Login() {
  const [email, setEmail] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [err, setErr] = useState<string | null>(null);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    if (!supabase) return;
    setState("sending");
    setErr(null);
    const { error } = await supabase.auth.signInWithOtp({
      email: email.trim(),
      options: { shouldCreateUser: false, emailRedirectTo: location.origin },
    });
    if (error) {
      setState("idle");
      setErr(/signup|not allowed|not found/i.test(error.message) ? "That email isn't on the invite list." : error.message);
    } else setState("sent");
  }

  return (
    <div className="login">
      <form className="login-card" onSubmit={send}>
        <img src="/icon.svg" width={48} height={48} alt="" />
        <h1>Macro Map</h1>
        {!supabase ? (
          <p className="muted">This build isn't connected to the database yet.</p>
        ) : state === "sent" ? (
          <p>Check <b>{email}</b> for a sign-in link. You can close this tab; the link opens the map.</p>
        ) : (
          <>
            <p className="muted">Invite only. Enter your email and we'll send a sign-in link.</p>
            <input className="input" type="email" required autoFocus placeholder="you@example.com" value={email}
              onChange={(e) => setEmail(e.target.value)} />
            <button className="btn primary wide" disabled={state === "sending"}>
              {state === "sending" ? "Sending…" : "Email me a link"}
            </button>
            {err && <div className="error">{err}</div>}
          </>
        )}
      </form>
    </div>
  );
}
