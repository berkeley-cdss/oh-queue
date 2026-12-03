import "bootstrap/dist/css/bootstrap.min.css";
// The pages outside a course' stylesheet, with UC Berkeley's colors and the site
// header, so the course pages look like them, and like sections and seating.
import "../oh_queue/static/pages/css/style.css";
import { createRoot } from "react-dom/client";
import { App } from "./components/app";
import "./style.css";
// sweetalert2's own build adds this as a <style> element, which the
// Content-Security-Policy refuses (oh_queue/security_headers.py), so the
// components import the build without it and it's bundled here.
import "sweetalert2/dist/sweetalert2.css";

createRoot(document.getElementById("content")).render(<App />);
