# ZimShire Frontend

Standalone React 18 + TypeScript + Vite frontend for the ZimShire investment research assistant.

## Prerequisites

- Node.js 20+
- ZimShire backend running at `http://localhost:8000`

## Quick start

```bash
cd frontend
npm ci
npm run dev
```

Opens at **http://localhost:5173** — proxies all `/api/*` requests to `http://localhost:8000`.

## Stack

| Layer | Choice |
|-------|--------|
| Framework | React 18 + TypeScript |
| Build | Vite 5 |
| Styles | Tailwind CSS (no component library) |
| SSE | Native `fetch` + `ReadableStream` |
| Markdown | `marked` + `DOMPurify` |
| State | React hooks + localStorage |

## API address

The app always calls `/api/*`. In development, Vite sends these requests to `http://localhost:8000` (see `vite.config.ts`). In Docker, nginx sends them to the `api` service.

## SSE event handling

The frontend handles all 6 SSE event types:

| Event | Behavior |
|-------|----------|
| `progress` | Animated badge: "Searching Buffett letters…" |
| `token` | Append to message bubble in real-time |
| `replace` | Replace all streamed content (a draft was rejected or failed) |
| `blocked` | Show amber warning bubble |
| `error` | Show red error bubble |
| `done` | Show grounded badge + sources citation panel |

## Structure

```
src/
  api/          # Typed API wrappers
  hooks/        # useUser, useChat
  components/   # Pure presentational components
  types/        # Shared TypeScript interfaces
  styles/       # Tailwind globals + markdown prose styles
```
