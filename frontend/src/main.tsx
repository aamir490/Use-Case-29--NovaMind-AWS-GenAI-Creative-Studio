import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { RuntimeErrorBoundary } from "./components/RuntimeErrorBoundary";
import "./styles.css";

document.documentElement.dataset.theme = "dark";
const root = document.getElementById("root");
if (!root) throw new Error("NovaMind root element is missing.");
createRoot(root).render(<StrictMode><RuntimeErrorBoundary><App /></RuntimeErrorBoundary></StrictMode>);
