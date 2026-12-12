import React from "react";
import ReactDOM from "react-dom/client";
import "./shared/styles/tokens.css";
import "./shared/styles/components.css";
import "./features/capture/capture.css";
import { App } from "./app/App";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
