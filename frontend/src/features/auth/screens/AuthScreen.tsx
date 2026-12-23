import { LogIn, Moon, Sun, UserPlus } from "lucide-react";
import { IconButton } from "../../../shared/components/IconButton";
import { IconOnlyButton } from "../../../shared/components/IconOnlyButton";
import { useTheme } from "../../../shared/hooks/useTheme";

import type { AuthMode } from "../types/authTypes";

type AuthScreenProps = {
  confirmPassword: string;
  displayName: string;
  email: string;
  error: string | null;
  isLoading: boolean;
  mode: AuthMode;
  password: string;
  onConfirmPasswordChange: (value: string) => void;
  onDisplayNameChange: (value: string) => void;
  onEmailChange: (value: string) => void;
  onModeChange: (value: AuthMode) => void;
  onPasswordChange: (value: string) => void;
  onSubmit: () => void;
};

export function AuthScreen({
  confirmPassword,
  displayName,
  email,
  error,
  isLoading,
  mode,
  onConfirmPasswordChange,
  onDisplayNameChange,
  onEmailChange,
  onModeChange,
  onPasswordChange,
  onSubmit,
  password
}: AuthScreenProps) {
  const { theme, toggleTheme } = useTheme();

  return (
    <main className="auth-screen">
      <div className="auth-theme-toggle">
        <IconOnlyButton
          icon={theme === "light" ? <Moon size={16} /> : <Sun size={16} />}
          label={theme === "light" ? "Dark mode" : "Light mode"}
          onClick={toggleTheme}
        />
      </div>
      <section className="auth-panel-card">
        <div className="auth-brand">
          <strong>Omnicall</strong>
          <span>Sign in to manage meeting transcripts.</span>
        </div>
        <div className="auth-tabs">
          <button className={mode === "login" ? "auth-tab auth-tab--active" : "auth-tab"} type="button" aria-pressed={mode === "login"} onClick={() => onModeChange("login")}>
            <LogIn size={16} />
            Login
          </button>
          <button className={mode === "register" ? "auth-tab auth-tab--active" : "auth-tab"} type="button" aria-pressed={mode === "register"} onClick={() => onModeChange("register")}>
            <UserPlus size={16} />
            Register
          </button>
        </div>
        <form
          className="auth-form"
          onSubmit={(event) => {
            event.preventDefault();
            onSubmit();
          }}
        >
          {mode === "register" ? (
            <label>
              <span>Name</span>
              <input value={displayName} autoComplete="name" required disabled={isLoading} onChange={(event) => onDisplayNameChange(event.target.value)} />
            </label>
          ) : null}
          <label>
            <span>Email</span>
            <input value={email} type="email" autoComplete="email" pattern="^[^@\s]+@[^@\s]+\.[^@\s]+$" required disabled={isLoading} onChange={(event) => onEmailChange(event.target.value)} />
          </label>
          <label>
            <span>Password</span>
            <input value={password} type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} required disabled={isLoading} onChange={(event) => onPasswordChange(event.target.value)} />
          </label>
          {mode === "register" ? (
            <label>
              <span>Confirm password</span>
              <input value={confirmPassword} type="password" autoComplete="new-password" required disabled={isLoading} onChange={(event) => onConfirmPasswordChange(event.target.value)} />
            </label>
          ) : null}
          <IconButton
            icon={mode === "login" ? <LogIn size={16} /> : <UserPlus size={16} />}
            label={mode === "login" ? "Login" : "Create account"}
            size="lg"
            variant="primary"
            disabled={isLoading || !email.trim() || !password || (mode === "register" && (!displayName.trim() || !confirmPassword))}
            type="submit"
          />
        </form>
        {error ? <div className="event-strip event-strip__error" role="alert">{error}</div> : null}
      </section>
    </main>
  );
}
