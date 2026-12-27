// Botón de llamada de voz con Vapi (fase 6).
// El SDK web se carga solo al pulsar «Llamar»; la clave pública y el id del
// asistente vienen en atributos data-* del contenedor #voice-app.

const app = document.getElementById("voice-app");

if (app) {
  const publicKey = app.dataset.publicKey || "";
  const assistantId = app.dataset.assistantId || "";
  const maxSeconds = Number(app.dataset.maxSeconds) || 300;

  const toggle = document.getElementById("voice-toggle");
  const status = document.getElementById("voice-status");
  const transcript = document.getElementById("voice-transcript");

  let vapi = null;
  let inCall = false;
  let starting = false;
  let hangTimer = null;

  const setStatus = (text) => {
    if (status) status.textContent = text;
  };

  const clearHangTimer = () => {
    if (hangTimer) {
      clearTimeout(hangTimer);
      hangTimer = null;
    }
  };

  const addMessage = (role, text) => {
    if (!transcript) return;
    const bubble = document.createElement("div");
    bubble.className = `voice-message ${role}`;
    bubble.textContent = text;
    transcript.appendChild(bubble);
    transcript.scrollTop = transcript.scrollHeight;
  };

  const setButtonState = ({ active, disabled, label }) => {
    if (!toggle) return;
    toggle.classList.toggle("is-active", active);
    toggle.textContent = label;
    toggle.disabled = disabled;
  };

  const loadVapi = async () => {
    if (vapi) return vapi;
    const module = await import(
      "https://cdn.jsdelivr.net/npm/@vapi-ai/web@3.1.1/+esm"
    );
    vapi = new module.default(publicKey);

    vapi.on("call-start", () => {
      starting = false;
      inCall = true;
      setButtonState({ active: true, disabled: false, label: "Colgar" });
      setStatus("En llamada");
      if (transcript) transcript.replaceChildren();
      clearHangTimer();
      hangTimer = setTimeout(() => {
        setStatus("Se alcanzó la duración máxima de la llamada.");
        if (vapi) vapi.stop();
      }, maxSeconds * 1000);
    });

    vapi.on("call-end", () => {
      starting = false;
      inCall = false;
      clearHangTimer();
      setButtonState({ active: false, disabled: false, label: "Llamar" });
      setStatus("Llamada terminada");
    });

    vapi.on("speech-start", () => {
      if (inCall) setStatus("La asistente está hablando");
    });

    vapi.on("speech-end", () => {
      if (inCall) setStatus("Te escucho…");
    });

    vapi.on("message", (message) => {
      if (!message || message.type !== "transcript") return;
      if (message.transcriptType && message.transcriptType !== "final") return;
      const text = (message.transcript || "").trim();
      if (!text) return;
      addMessage(message.role === "user" ? "user" : "assistant", text);
    });

    vapi.on("error", (error) => {
      console.error("Vapi error", error);
      starting = false;
      if (!inCall) {
        setButtonState({ active: false, disabled: false, label: "Llamar" });
        setStatus(
          "No se pudo completar la llamada. Revisa el micrófono e inténtalo de nuevo.",
        );
      }
    });

    return vapi;
  };

  if (toggle) {
    toggle.addEventListener("click", async () => {
      if (inCall) {
        toggle.disabled = true;
        setStatus("Colgando…");
        try {
          if (vapi) await vapi.stop();
        } finally {
          toggle.disabled = false;
        }
        return;
      }
      if (starting) return;
      starting = true;
      setButtonState({ active: false, disabled: true, label: "Conectando…" });
      setStatus("Conectando…");
      try {
        const instance = await loadVapi();
        await instance.start(assistantId);
      } catch (error) {
        console.error("No se pudo iniciar la llamada", error);
        starting = false;
        setButtonState({ active: false, disabled: false, label: "Llamar" });
        setStatus(
          "No se pudo iniciar la llamada. Revisa el micrófono e inténtalo de nuevo.",
        );
      }
    });
  }

  window.addEventListener("pagehide", () => {
    if (vapi && inCall) vapi.stop();
  });
}
