# LifePilot AI

A lightweight, 100% static AI chatbot powered by the Google Gemini API. Built using HTML, CSS and Vanilla JavaScript, with no backend or database.

**Live URL:** https://maseera-24.github.io/LifePilot-AI/

## Features

- 100% static and serverless architecture.
- Direct Gemini REST API integration.
- Real-time response streaming using Server-Sent Events (SSE).
- Stop generation using AbortController.
- Bring Your Own Key (BYOK): users provide their own Gemini API key.
- Multi-turn conversation context.
- Local chat history using browser localStorage.
- Markdown and code block rendering.
- Dark and light themes.
- Responsive desktop and mobile interface.

## Technology Stack

- HTML5
- CSS3
- Vanilla JavaScript (ES6+)
- Google Gemini REST API

## Run Locally

1. Clone or download this repository.
2. Open the project folder.
3. Open `index.html` in a browser.

Alternatively, use VS Code Live Server.

## Configure Gemini API

1. Visit https://aistudio.google.com/apikey.
2. Generate your own Gemini API key.
3. Open LifePilot AI.
4. Navigate to Settings and API Key.
5. Enter your key and connect.

## Security Warning

LifePilot AI is a static frontend application. Gemini requests are sent directly from the browser.

- API keys are held in JavaScript memory for the active tab.
- Keys are not intentionally saved in localStorage, sessionStorage or cookies.
- Never hardcode a shared API key in public source code.
- Each user should provide their own API key.
- Users are responsible for monitoring their own API usage.

A static frontend cannot completely hide an API key from the person using that browser.

## Deployment — GitHub Pages

1. Push the project to the GitHub repository.
2. Open repository Settings.
3. Select Pages.
4. Choose Deploy from a branch.
5. Select `main` as the branch.
6. Select `/ (root)` as the folder.
7. Click Save.

Your website will be available at:

https://maseera-24.github.io/LifePilot-AI/

## Project Structure

```text
LifePilot-AI/
├── index.html
├── style.css
├── script.js
├── assets/
│   └── logo.svg
├── README.md
└── .gitignore
```

## Important

This version intentionally does not use Flask, Python, Node.js, SQLite, MongoDB or any backend server. It is designed to remain lightweight and compatible with GitHub Pages.