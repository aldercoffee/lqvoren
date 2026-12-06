// Generic plugin card: copy buttons for what any OpenAI- or Anthropic-compatible app asks for, and setup notes.
// `ui` is the launcher's component kit, `server` the current service (the key is masked; the copy button asks the program).
export default function render({ ui, server, copyKey }) {
  const { h, card, icon, iconButton, copyText } = ui;
  const row = (label, value, onCopy) => h('div', { class: 'kv-row' }, h('span', { class: 'kv-k' }, label),
    h('code', { class: 'kv-v mono' }, value), iconButton({ icon: 'content_copy', label: 'Copy' + label, onClick: onCopy || (() => copyText(value, label)) }));
  if (!server) return card('Generic', { icon: 'content_copy' }, h('p', { class: 'muted' }, 'No service available yet (start an engine first).'));
  const rows = [row('Base URL', server.base_url), row('Model name', server.model)];
  if (server.needs_key) rows.push(row('API key', server.key_masked || '(in the key field on the API page)', copyKey));
  return card('Generic: enter into your app', { icon: 'content_copy', subtitle: 'Does not modify any files; these are the items most apps ask about' },
    ...rows,
    h('ul', { class: 'muted small generic-notes' },
      h('li', {}, 'Choose the interface type "OpenAI compatible" (also called Chat Completions); for apps using the Anthropic format, remove the trailing /v1 from the Base URL.'),
      h('li', {}, server.needs_key ? 'Enter the key above as the API Key.' : 'Enter any character as the API Key (for example none); local access is not checked.'),
      h('li', {}, "'Model name' must match exactly what is above, including spaces and capitalization."),
      h('li', {}, "When using the app on another computer, replace 127.0.0.1 with this computer's LAN address, and first turn on 'LAN access' on the API page.")));
}
