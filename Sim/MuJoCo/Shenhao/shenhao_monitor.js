(() => {
  const {port, operator} = document.currentScript.dataset;
  const status = document.getElementById("controlStatus");
  const connect = document.getElementById("connectState");
  const display = document.getElementById("jointTelemetry");

  function showFeedback(payload) {
    const position = payload.joint_position;
    const current = payload.joint_current;
    if (payload.type !== "feedback" || position?.length !== 5 || current?.length !== 5) return;
    const rows = new DocumentFragment();
    for (let joint = 0; joint < 5; joint++) {
      const row = document.createElement("p");
      row.textContent = `J${joint + 1}    ${Number(position[joint]).toFixed(2)}°    ${Number(current[joint]).toFixed(0)} mA`;
      rows.appendChild(row);
    }
    display.replaceChildren(rows);
  }

  function startStateOnlyMonitor(error) {
    console.warn("Shenhao 3D display unavailable; starting independent joint feedback", error);
    document.getElementById("urdfStatus").textContent = "3D 视图不可用 · 关节反馈仍可查看";
    const button = connect.cloneNode(true);
    connect.replaceWith(button);
    button.disabled = false;
    let wanted = true;
    let socket = null;
    let retry;

    function connectState() {
      button.textContent = "断开状态";
      status.textContent = "正在连接关节反馈…";
      const connection = new WebSocket(`ws://${location.hostname}:${port}/state`);
      socket = connection;
      connection.onopen = () => {
        status.textContent = `状态已连接 · 运动由 ${operator} 操作`;
      };
      connection.onmessage = event => {
        try { showFeedback(JSON.parse(event.data)); }
        catch (error) { console.warn("Invalid Shenhao feedback frame", error); }
      };
      connection.onclose = () => {
        if (socket !== connection) return;
        socket = null;
        if (wanted) {
          status.textContent = "反馈连接中断，正在重试…";
          retry = setTimeout(connectState, 900);
        }
      };
    }

    button.addEventListener("click", () => {
      wanted = !wanted;
      if (wanted) {
        connectState();
      } else {
        clearTimeout(retry);
        const previous = socket;
        socket = null;
        previous?.close();
        button.textContent = "连接状态";
        status.textContent = "已断开关节反馈";
      }
    });
    connectState();
  }

  import("/src/main.js").then(async app => {
    await app.shenhaoReady;
    connect.disabled = false;
    connect.click();
  }).catch(startStateOnlyMonitor);
})();
