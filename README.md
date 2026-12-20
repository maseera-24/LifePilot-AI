# LifePilot AI

A 100% static, lightweight, general-purpose AI chatbot powered directly by the **Google Gemini REST API** — built with HTML5, CSS3, and Vanilla JavaScript, ready for **GitHub Pages**.

Live URL (when deployed): `https://maseera-24.github.io/LifePilot-AI/`

## Features

- **100% Static & Serverless**: No Python, Node.js, or database required.
- **Direct Gemini REST Streaming**: Real-time SSE streaming (`streamGenerateContent?alt=sse`) with `AbortController` stop generation.
- **BYOK (Bring Your Own Key)**: Enter your Gemini API key in the Settings modal; kept in JavaScript memory only for the current tab.
- **Multi-Turn Context**: Bounded conversation history sent per request.
- **Local Chat History**: Conversations and titles saved in `localStorage` with New Chat, switch, delete, and Clear All.
- **Markdown & Code Blocks**: Safe HTML-escaped Markdown rendering with headings, lists, tables, links, and copyable code blocks.
- **Dark & Light Themes**: Refined dark-first UI with optional light theme.
- **Responsive Design**: Collapsible desktop sidebar and slide-in mobile drawer.

## Technologies

- HTML5
- CSS3
- Vanilla JavaScript (ES6+)
- Google Gemini REST API (`v1beta`)

## How to Run Locally

Because this is a 100% static site, you can open `index.html` directly in your browser or serve it with any static file server (e.g. VS Code Live Server).

## How to Configure a Gemini API Key

1. Get a free or paid API key from [Google AI Studio](https://aistudio.google.com/apikey).
2. Open **Settings & API Key** in LifePilot AI.
3. Paste your key, click **Connect / Save Key** (and optionally **Test Connection**).

## API Key Security Warning

This is a **100% static frontend application** with no backend server. Requests go directly from your browser to Google's Gemini API:

- Your API key is held **only in JavaScript memory** for the active tab and is never saved to `localStorage`, `sessionStorage`, cookies, or source code.
- Because all requests run in the browser, anyone can inspect their own browser's network requests. **Never hardcode a shared developer API key** into a public static site. Each visitor should use their own Gemini API key and monitor their Google API usage.

## GitHub Pages Deployment

1. Push this repository to `https://github.com/maseera-24/LifePilot-AI`.
2. In GitHub, go to **Settings → Pages**.
3. Under **Build and deployment**, set **Source** to **Deploy from a branch**, select `main` and `/ (root)`, and click **Save**.
4. Your site will be live at `https://maseera-24.github.io/LifePilot-AI/`.
