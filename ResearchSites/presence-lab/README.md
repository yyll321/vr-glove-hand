# 水下临场感文献工作台

用仍受支持的 Node.js LTS 在本目录执行：

    npm run build
    npm test

本地运行验收服务可以用 node scripts/check.mjs --serve，端口 8462。检查结果包括种子文献与筛选、收藏、笔记、并发更新冲突、无 D1 时的返回等。仓库包含初始文献数据及数据库 schema。已部署实例的实时状态需要从原实例另行导出。原实例部署绑定可在旧机离线包 Offline/PresenceLab 中找到，只有复用原部署时才复制到本目录 .openai/hosting.json。
