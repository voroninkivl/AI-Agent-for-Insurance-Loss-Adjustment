export function createLocalMessage(
  role,
  content,
  payload = {},
  id = `${role}-${Date.now()}-${Math.random().toString(16).slice(2)}`,
) {
  return {
    id,
    role,
    content,
    payload,
    created_at: new Date().toISOString(),
  };
}
