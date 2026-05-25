import { useState } from "react";
import { ArrowUp, LockKeyhole, LogIn, ShieldCheck, UserRound } from "lucide-react";
import { login as loginRequest } from "../../shared/api/auth.js";

export function LoginPage({ onLogin }) {
  const [username, setUsername] = useState("ivan.ivanov");
  const [password, setPassword] = useState("demo");
  const [error, setError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);

  const canSubmit = username.trim().length > 0 && password.trim().length > 0 && !isSubmitting;

  const submit = async (event) => {
    event.preventDefault();
    if (!canSubmit) {
      return;
    }

    setIsSubmitting(true);
    setError("");
    try {
      const payload = await loginRequest({
        username: username.trim(),
        password,
      });
      onLogin(payload.user);
    } catch (requestError) {
      setError(`Не удалось войти: ${requestError.message}`);
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <main className="auth-screen">
      <aside className="auth-panel" aria-label="Сервис">
        <div className="brand-mark">
          <ShieldCheck size={28} aria-hidden="true" />
        </div>
        <div>
          <p className="brand-title">Loss Adjustment Analyzer</p>
          <p className="brand-copy">Рабочее место специалиста по урегулированию страховых случаев.</p>
        </div>
      </aside>

      <section className="login-shell" aria-labelledby="login-title">
        <div className="login-card">
          <div className="login-heading">
            <span className="login-icon" aria-hidden="true">
              <LogIn size={23} />
            </span>
            <div>
              <h1 id="login-title">Вход</h1>
              <p>Продолжите анализ страховых случаев</p>
            </div>
          </div>

          <form className="login-form" onSubmit={submit}>
            <label className="field">
              <span>Логин</span>
              <span className="input-frame">
                <UserRound size={20} aria-hidden="true" />
                <input
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                  placeholder="ivan.ivanov"
                  autoComplete="username"
                />
              </span>
            </label>

            <label className="field">
              <span>Пароль</span>
              <span className="input-frame">
                <LockKeyhole size={20} aria-hidden="true" />
                <input
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="Введите пароль"
                  type="password"
                  autoComplete="current-password"
                />
              </span>
            </label>

            {error ? <p className="form-error">{error}</p> : null}

            <button className="primary-action" type="submit" disabled={!canSubmit}>
              {isSubmitting ? "Входим" : "Войти"}
              <ArrowUp size={20} aria-hidden="true" />
            </button>
          </form>
        </div>
      </section>
    </main>
  );
}
