import { useEffect, useState } from "react";
import { api, getCurrentUser, setCurrentUser } from "./api";
import type { User } from "./types";
import AssistantPage from "./components/AssistantPage";
import DocumentsPage from "./components/DocumentsPage";

type Page = "assistant" | "documents";

export default function App() {
  const [users, setUsers] = useState<User[]>([]);
  const [userId, setUserId] = useState<string | null>(getCurrentUser());
  const [page, setPage] = useState<Page>("assistant");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<User[]>("/api/users")
      .then((list) => {
        setUsers(list);
        if (!userId || !list.some((u) => u.user_id === userId)) chooseUser(list[0].user_id);
      })
      .catch((e) => setError(`Cannot reach the API: ${e.message}`));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function chooseUser(id: string) {
    setCurrentUser(id);
    setUserId(id);
  }

  const user = users.find((u) => u.user_id === userId) ?? null;
  if (user && page === "documents" && user.role !== "admin") setPage("assistant");

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-name">Meridian Mutual</span>
          <span className="brand-sub">Claims Assistant · local POC</span>
        </div>
        <nav className="tabs">
          <button className={page === "assistant" ? "active" : ""} onClick={() => setPage("assistant")}>
            Assistant
          </button>
          {user?.role === "admin" && (
            <button className={page === "documents" ? "active" : ""} onClick={() => setPage("documents")}>
              Documents
            </button>
          )}
        </nav>
        <label className="user-picker">
          <span>Test user</span>
          <select value={userId ?? ""} onChange={(e) => chooseUser(e.target.value)}>
            {users.map((u) => (
              <option key={u.user_id} value={u.user_id}>
                {u.name}
              </option>
            ))}
          </select>
        </label>
      </header>
      {error && <div className="banner error">{error}</div>}
      {user && (
        <main className="main" key={user.user_id}>
          {page === "assistant" && <AssistantPage user={user} />}
          {page === "documents" && <DocumentsPage />}
        </main>
      )}
    </div>
  );
}
