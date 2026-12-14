import React from "react";
import ReactDOM from "react-dom/client";
// Shared styles first: each feature imports its own stylesheet, which must win over these.
import "./shared/styles/tokens.css";
import "./shared/styles/components.css";
import { App } from "./app/App";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
