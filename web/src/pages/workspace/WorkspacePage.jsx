import { Sidebar } from "../../features/chat-list/ui/Sidebar.jsx";
import { ChatResult } from "../../features/chat-session/ui/ChatResult.jsx";
import { ProfileModal } from "../../features/profile/ui/ProfileModal.jsx";
import { AgentComposer } from "../../features/scenario-selector/ui/AgentComposer.jsx";
import { useWorkspacePage } from "./model/useWorkspacePage.js";

export function WorkspacePage({ user, onLogout, onUserUpdate }) {
  const workspace = useWorkspacePage({ user });

  return (
    <main className="app-screen">
      <Sidebar
        user={user}
        chats={workspace.chats}
        activeChatId={workspace.activeChatId}
        onLogout={onLogout}
        onOpenProfile={workspace.openProfile}
        onNewChat={workspace.resetChat}
        onOpenChat={workspace.openChat}
      />
      <section
        ref={workspace.chatViewportRef}
        className={workspace.hasStarted ? "workspace chat-workspace" : "workspace"}
        aria-labelledby="workspace-title"
      >
        {workspace.hasStarted ? (
          <ChatResult
            title={workspace.title}
            scenario={workspace.activeScenario}
            analysisResult={workspace.analysisResult}
            searchResults={workspace.searchResults}
            assistantMessage={workspace.assistantMessage}
            messages={workspace.chatMessages}
            analysisResultsById={workspace.analysisResultsById}
            errorMessage={workspace.errorMessage}
          />
        ) : (
          <div className="workspace-center">
            <h1 id="workspace-title">{workspace.title}</h1>
            <AgentComposer {...workspace.composerProps} />
          </div>
        )}

        {workspace.hasStarted ? (
          <div className="chat-composer">
            <AgentComposer {...workspace.composerProps} compact />
          </div>
        ) : null}
        {workspace.isProfileOpen ? (
          <ProfileModal
            user={user}
            onClose={workspace.closeProfile}
            onUserUpdate={onUserUpdate}
          />
        ) : null}
      </section>
    </main>
  );
}
