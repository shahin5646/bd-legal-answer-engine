import { useState } from "react";
import type { Conversation } from "../types";

interface SidebarProps {
  open: boolean;
  conversations: Conversation[];
  activeId: string;
  onClose: () => void;
  onNewChat: () => void;
  onSelect: (id: string) => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
}

export function Sidebar({
  open,
  conversations,
  activeId,
  onClose,
  onNewChat,
  onSelect,
  onRename,
  onDelete,
}: SidebarProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");

  const startRename = (conv: Conversation) => {
    setEditingId(conv.id);
    setDraftTitle(conv.title);
  };

  const commitRename = (id: string) => {
    const trimmed = draftTitle.trim();
    if (trimmed) {
      onRename(id, trimmed);
    }
    setEditingId(null);
  };

  return (
    <>
      {open && (
        <div
          className="sidebar-backdrop"
          onClick={onClose}
          aria-hidden="true"
        />
      )}
      <aside
        className={`sidebar ${open ? "is-open" : ""}`}
        aria-label="Conversations sidebar"
      >
        <div className="sidebar-top">
          <button
            type="button"
            className="btn sidebar-new-btn"
            onClick={onNewChat}
          >
            + New chat
          </button>
          <button
            type="button"
            className="icon-btn sidebar-close-btn"
            onClick={onClose}
            aria-label="Close sidebar"
          >
            ✕
          </button>
        </div>

        <nav className="sidebar-list" aria-label="Conversation history">
          {conversations.length === 0 ? (
            <p className="sidebar-empty">No saved conversations yet.</p>
          ) : (
            conversations.map((conv) => {
              const isActive = conv.id === activeId;
              const isEditing = editingId === conv.id;
              return (
                <div
                  key={conv.id}
                  className={`sidebar-item ${isActive ? "is-active" : ""}`}
                >
                  {isEditing ? (
                    <form
                      className="sidebar-rename-form"
                      onSubmit={(e) => {
                        e.preventDefault();
                        commitRename(conv.id);
                      }}
                    >
                      <input
                        type="text"
                        className="sidebar-rename-input"
                        aria-label="Rename conversation"
                        value={draftTitle}
                        onChange={(e) => setDraftTitle(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Escape") setEditingId(null);
                        }}
                        autoFocus
                      />
                      <button type="submit" className="icon-btn" aria-label="Save title">
                        ✓
                      </button>
                    </form>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="sidebar-item-btn"
                        onClick={() => onSelect(conv.id)}
                        title={conv.title}
                      >
                        <span className="sidebar-item-title">{conv.title}</span>
                      </button>
                      <div className="sidebar-item-actions">
                        <button
                          type="button"
                          className="icon-btn"
                          aria-label={`Rename ${conv.title}`}
                          onClick={() => startRename(conv)}
                          title="Rename"
                        >
                          ✎
                        </button>
                        <button
                          type="button"
                          className="icon-btn"
                          aria-label={`Delete ${conv.title}`}
                          onClick={() => onDelete(conv.id)}
                          title="Delete"
                        >
                          🗑
                        </button>
                      </div>
                    </>
                  )}
                </div>
              );
            })
          )}
        </nav>
      </aside>
    </>
  );
}
