import { useState } from "react";
import { supabase } from "./api";

export default function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mode, setMode] = useState<"password" | "link">("password");
  const [state, setState] = useState<"idle" | "busy" | "sent">("idle");
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!supabase) return;
    setState("busy");
    setErr(null);
    if (mode === "password") {
      const { error } = await supabase.auth.signInWithPassword({ email: email.trim(), password });
      setState("idle");
      if (error) setErr(/invalid/i.test(error.message) ? "Email or password doesn't match." : error.message);
      return;
    }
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
      <form className="login-card" onSubmit={submit}>
        <img src="/icon.svg" width={48} height={48} alt="" />
        <h1>Macro Map</h1>
        {!supabase ? (
          <p className="muted">This build isn't connected to the database yet.</p>
        ) : state === "sent" ? (
          <p>Check <b>{email}</b> for a sign-in link. The link opens the map.</p>
        ) : (
          <>
            <p className="muted">Invite only.</p>
            <input className="input" type="email" required autoFocus autoComplete="username" placeholder="Email"
              value={email} onChange={(e) => setEmail(e.target.value)} />
            {mode === "password" && (
              <input className="input" type="password" required autoComplete="current-password" placeholder="Password"
                value={password} onChange={(e) => setPassword(e.target.value)} />
            )}
            <button className="btn primary wide" disabled={state === "busy"}>
              {state === "busy" ? "Working…" : mode === "password" ? "Sign in" : "Email me a link"}
            </button>
            <button type="button" className="link small" onClick={() => { setMode(mode === "password" ? "link" : "password"); setErr(null); }}>
              {mode === "password" ? "Email me a sign-in link instead" : "Sign in with a password instead"}
            </button>
            {err && <div className="error">{err}</div>}
          </>
        )}
      </form>
    </div>
  );
}

/** Small form in the account menu to set or change your password. */
export function ChangePassword({ onDone }: { onDone: () => void }) {
  const [pw, setPw] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!supabase) return;
    const { error } = await supabase.auth.updateUser({ password: pw });
    if (error) setMsg(error.message);
    else { setMsg("Password saved."); setPw(""); setTimeout(onDone, 1200); }
  }
  return (
    <form className="pad" onSubmit={save} style={{ display: "grid", gap: 8 }}>
      <input className="input" type="password" minLength={8} required autoComplete="new-password"
        placeholder="New password (8+ characters)" value={pw} onChange={(e) => setPw(e.target.value)} />
      <button className="btn primary">Save password</button>
      {msg && <div className="small muted">{msg}</div>}
    </form>
  );
}
