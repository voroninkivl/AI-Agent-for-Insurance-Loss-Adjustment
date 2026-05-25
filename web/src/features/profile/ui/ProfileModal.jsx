import { useEffect, useRef, useState } from "react";
import { Camera, X } from "lucide-react";
import { formatDepartment } from "../../../entities/chat/model/chat-helpers.js";
import { uploadProfilePhoto } from "../../../shared/api/uploads.js";
import { Avatar } from "../../chat-list/ui/Sidebar.jsx";

export function ProfileModal({ user, onClose, onUserUpdate }) {
  const fileInputRef = useRef(null);
  const [isUploading, setIsUploading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const uploadPhoto = async (event) => {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }

    setIsUploading(true);
    setError("");
    try {
      const response = await uploadProfilePhoto({ file });
      onUserUpdate(response.user);
    } catch (requestError) {
      setError(`Не удалось загрузить фото: ${requestError.message}`);
    } finally {
      setIsUploading(false);
      event.target.value = "";
    }
  };

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={onClose}>
      <section
        className="profile-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="profile-modal-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <button className="modal-close" type="button" onClick={onClose} aria-label="Закрыть">
          <X size={22} />
        </button>

        <div className="profile-modal-head">
          <Avatar user={user} size={70} />
          <div>
            <h2 id="profile-modal-title">{user.display_name}</h2>
            <p>{user.username}</p>
          </div>
        </div>

        <dl className="profile-details">
          <div>
            <dt>Роль</dt>
            <dd>{user.role}</dd>
          </div>
          <div>
            <dt>Департамент</dt>
            <dd>{formatDepartment(user.department_code)}</dd>
          </div>
          <div>
            <dt>Агент по умолчанию</dt>
            <dd>{user.default_assistant_code}</dd>
          </div>
        </dl>

        <div className="profile-photo-actions">
          <input ref={fileInputRef} type="file" accept="image/*" onChange={uploadPhoto} hidden />
          <button
            className="secondary-action"
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={isUploading}
          >
            <Camera size={20} />
            <span>{isUploading ? "Загружаю фото" : "Загрузить фото"}</span>
          </button>
          {error ? <p className="form-error">{error}</p> : null}
        </div>
      </section>
    </div>
  );
}
