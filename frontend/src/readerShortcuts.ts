export const readerShortcuts = [
    {key: "j", description: "Open Jump to menu", action: "jump"},
    {key: "/", description: "Focus message", action: "message"},
    {key: ".", description: "Open answers", action: "answers"},
    {key: "?", description: "Show keyboard shortcuts", action: "help"},
    {key: "a–z / y", description: "Choose an answer or accept yes"},
    {key: "Arrow keys", description: "Move between options"},
    {key: "Enter", description: "Next question or review answers"},
    {key: "Shift+Enter", description: "Previous question; newline in message or free answer (Esc, then Shift+Enter to go back)"},
    {key: "Tab", description: "Move to the optional note"},
    {key: "Escape", description: "Leave a field or hide composer; back or close in menus"},
    {key: "n / m / PageUp / PageDown", description: "Turn pages in e-ink"},
] as const
