// A stand-in for the voices of the device: writes down what was said and who was shown at that moment. Runs inside the page.
module.exports = ([voices, pace]) => {
  window.said = [];
  let queue = [], now = null, timer;
  const next = () => {
    now = queue.shift() || null;
    if (!now) return;
    const u = now, x = document.querySelector('.agent.talks');
    if (u.text) window.said.push({ text: u.text, voice: u.voice?.name, tone: `${u.pitch} ${u.rate}`, who: x?.style.getPropertyValue('--a'), bubble: document.querySelector('.bubble')?.textContent || '', works: Boolean(x?.classList.contains('run')) });
    timer = setTimeout(() => { now = null; u.onend?.({}); next(); }, u.text.length * pace);
  };
  Object.defineProperty(window, 'SpeechSynthesisUtterance', { value: class { constructor(text) { this.text = text; } } });
  Object.defineProperty(window, 'speechSynthesis', { value: {
    get speaking() { return Boolean(now); },
    getVoices: () => voices.map(([name, lang, localService]) => ({ name, lang, localService })),
    speak(u) { queue.push(u); if (!now) next(); },
    cancel() { clearTimeout(timer); const was = [now, ...queue].filter(Boolean); queue = []; now = null; was.forEach((u) => u.onerror?.({ error: 'canceled' })); },
  } });
};
