import { showScreen } from "../main.js?v=17";

export function initCreateCode() {
  const codeInput = document.getElementById("code-input");
  const createBtn = document.getElementById("code-create-btn");

  createBtn.onclick = async () => {
    const code = codeInput.value.trim();
    if (!code) return alert("Kodni kiriting");
    if (code.length < 6) return alert("Kod kamida 6 belgidan iborat bo'lishi kerak");
    if (code.length > 16) return alert("Kod 16 belgidan uzun bo'lishi mumkin emas");
    if (!/^[A-Za-z0-9_-]+$/.test(code)) return alert("Kodda faqat lotin harflari, raqamlar, '_' va '-' bo'lishi mumkin");
    try {
      const { api } = await import("../api.js");
      const room = await api.createRoom(false, code);
      const { setState } = await import("../state.js");
      setState({ roomId: room.id });
      showScreen("room");
    } catch (err) {
      alert("Xatolik: " + err.message);
    }
  };

  document.querySelector("#create-code-screen .back-btn").onclick = () => showScreen("room-choice");
}

export function stopCreateCode() {}