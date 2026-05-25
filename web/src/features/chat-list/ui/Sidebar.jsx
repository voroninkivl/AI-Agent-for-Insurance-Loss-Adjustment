import { LogOut, Pencil, Search, UserRound } from "lucide-react";
import { formatDepartment, profilePhotoSrc } from "../../../entities/chat/model/chat-helpers.js";

export function Sidebar({ chats, user, activeChatId, onLogout, onOpenProfile, onNewChat, onOpenChat }) {
  return (
    <aside className="sidebar" aria-label="Навигация">
      <button className="new-chat" type="button" data-testid="new-chat" onClick={onNewChat}>
        <Pencil size={24} aria-hidden="true" />
        <span>Новый чат</span>
      </button>

      <button className="sidebar-search" type="button">
        <Search size={22} aria-hidden="true" />
        <span>Поиск</span>
      </button>

      <nav className="recent-block" aria-labelledby="recent-title">
        <h2 id="recent-title">Недавние</h2>
        {chats.length ? (
          <ul>
            {chats.map((chat) => (
              <li key={chat.id}>
                <button
                  className={chat.id === activeChatId ? "active" : ""}
                  type="button"
                  title={chat.title}
                  onClick={() => onOpenChat(chat)}
                >
                  {chat.title}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty-chats">Чатов пока нет</p>
        )}
      </nav>

      <div className="profile">
        <button className="profile-main" type="button" onClick={onOpenProfile} aria-label="Открыть профиль">
          <Avatar user={user} size={30} />
          <span className="profile-text">
            <strong>{user.display_name}</strong>
            <small>{user.role}</small>
            <small>{formatDepartment(user.department_code)}</small>
          </span>
        </button>
        <button className="logout-button" type="button" onClick={onLogout} aria-label="Выйти">
          <LogOut size={20} />
        </button>
      </div>
    </aside>
  );
}

export function Avatar({ user, size = 30 }) {
  const photoUrl = profilePhotoSrc(user);
  return (
    <span className={photoUrl ? "avatar has-photo" : "avatar"} aria-hidden="true">
      {photoUrl ? <img src={photoUrl} alt="" /> : <UserRound size={size} />}
    </span>
  );
}
