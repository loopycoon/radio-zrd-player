import { showWebView } from "./api"

// Show the static launch screen before React, its styles or the API can delay it.
if (location.pathname === "/closed/") showWebView()
const opening = document.getElementById("opening")!
const slow = setTimeout(() => {
  opening.textContent = "Загрузка занимает больше времени, чем обычно."
}, 8000)
import("./main").catch(() => {
  opening.setAttribute("role", "alert")
  opening.textContent = "Не удалось загрузить приложение."
}).finally(() => clearTimeout(slow))
