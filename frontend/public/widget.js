(function () {
  const currentScript = document.currentScript;
  const twinHandle = currentScript?.getAttribute('data-twin') || 'harshal';
  const appDomain = currentScript?.getAttribute('data-domain') || window.location.origin;

  const container = document.createElement('div');
  container.id = 'pavtar-widget-root';
  container.style.cssText = `
    position: fixed;
    bottom: 24px;
    right: 24px;
    z-index: 999999;
    font-family: Archivo, system-ui, -apple-system, sans-serif;
  `;

  const button = document.createElement('button');
  button.type = 'button';
  button.setAttribute('aria-label', 'Open ParaMe twin widget');
  button.setAttribute('aria-expanded', 'false');
  button.style.cssText = `
    position: relative;
    width: 56px;
    height: 56px;
    border-radius: 9999px;
    background: #131311;
    border: 1px solid rgba(242,239,230,0.18);
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.55);
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    transition: transform 140ms cubic-bezier(0.2, 0, 0, 1), border-color 140ms cubic-bezier(0.2, 0, 0, 1), background-color 140ms cubic-bezier(0.2, 0, 0, 1);
  `;
  button.innerHTML = `
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#F2EFE6" stroke-width="1.75" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true">
      <path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Z"/>
      <path d="M19 10v2a7 7 0 0 1-14 0v-2"/>
      <line x1="12" x2="12" y1="19" y2="22"/>
    </svg>
    <span aria-hidden="true" style="position:absolute;top:2px;right:2px;width:10px;height:10px;border-radius:9999px;background:#FF4A1C;border:2px solid #0B0B0A;"></span>
  `;

  button.onmouseenter = () => {
    button.style.background = '#24231F';
    button.style.borderColor = 'rgba(242,239,230,0.32)';
  };
  button.onmouseleave = () => {
    button.style.background = '#131311';
    button.style.borderColor = 'rgba(242,239,230,0.18)';
  };

  const iframeContainer = document.createElement('div');
  iframeContainer.style.cssText = `
    position: fixed;
    bottom: 92px;
    right: 24px;
    width: 380px;
    height: 580px;
    border-radius: 14px;
    overflow: hidden;
    box-shadow: 0 20px 48px rgba(0, 0, 0, 0.72);
    border: 1px solid rgba(242,239,230,0.18);
    background: #0B0B0A;
    display: none;
    transition: opacity 160ms cubic-bezier(0.2, 0, 0, 1);
  `;

  const iframe = document.createElement('iframe');
  iframe.src = `${appDomain}/u/${twinHandle}?embed=true`;
  iframe.style.cssText = 'width: 100%; height: 100%; border: none;';
  iframe.allow = 'camera; microphone; autoplay';

  iframeContainer.appendChild(iframe);

  let isOpen = false;
  button.onclick = () => {
    isOpen = !isOpen;
    iframeContainer.style.display = isOpen ? 'block' : 'none';
    button.setAttribute('aria-expanded', String(isOpen));
    button.style.transform = isOpen ? 'scale(0.94)' : 'scale(1)';
  };

  container.appendChild(iframeContainer);
  container.appendChild(button);
  document.body.appendChild(container);
})();
