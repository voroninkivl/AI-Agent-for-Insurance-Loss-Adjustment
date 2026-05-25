import { useEffect, useState } from "react";
import { clearStoredActiveChatId } from "../entities/chat/model/active-chat-storage.js";
import { LoginPage } from "../pages/login/LoginPage.jsx";
import { WorkspacePage } from "../pages/workspace/WorkspacePage.jsx";
import { getCurrentUser, logout as clearAuthSession } from "../shared/api/auth.js";
import { authExpiredEventName, getAccessToken } from "../shared/api/client.js";

const USER_STORAGE_KEY = "loss-adjustment-analyzer.current-user";

function readStoredUser() {
  if (!getAccessToken()) {
    return null;
  }
  try {
    const value = window.localStorage.getItem(USER_STORAGE_KEY);
    return value ? JSON.parse(value) : null;
  } catch {
    return null;
  }
}

function persistUser(user) {
  try {
    if (!user) {
      window.localStorage.removeItem(USER_STORAGE_KEY);
      return;
    }
    window.localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user));
  } catch {
    // ignore storage failures
  }
}

export default function App() {
  const [currentUser, setCurrentUser] = useState(() => readStoredUser());

  const login = (user) => {
    clearStoredActiveChatId(user.id);
    setCurrentUser(user);
  };

  const logout = () => {
    clearAuthSession();
    setCurrentUser(null);
  };

  useEffect(() => {
    persistUser(currentUser);
  }, [currentUser]);

  useEffect(() => {
    const handleAuthExpired = () => setCurrentUser(null);
    window.addEventListener(authExpiredEventName(), handleAuthExpired);
    return () => window.removeEventListener(authExpiredEventName(), handleAuthExpired);
  }, []);

  useEffect(() => {
    if (!currentUser || !getAccessToken()) {
      return;
    }
    getCurrentUser()
      .then(setCurrentUser)
      .catch(() => logout());
  }, []);

  if (!currentUser) {
    return <LoginPage onLogin={login} />;
  }

  return <WorkspacePage user={currentUser} onLogout={logout} onUserUpdate={setCurrentUser} />;
}
