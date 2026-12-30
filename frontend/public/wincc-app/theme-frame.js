'use strict';
/* 日间 / 黑暗：WinCC、网络拓扑、监控视频拓扑三个独立页面共用（选择由系统顶栏改，见 src/theme.js）。
   按本机记的选择给 <html> 加 data-theme；系统里一换，storage 事件会通知到这里，不用刷新。打印永远日间。
   导出的离线 HTML 里没有这个文件，保持日间。 */
(() => {
  const mq = matchMedia('(prefers-color-scheme: dark)');
  let printing = false;
  const paint = () => {
    let m = 'day'; try { m = localStorage.getItem('theme') || 'day'; } catch { /* 读不了就用日间 */ }
    document.documentElement.dataset.theme = !printing && (m === 'dark' || (m === 'auto' && mq.matches)) ? 'dark' : 'light';
    dispatchEvent(new Event('themechange'));
  };
  paint();
  mq.addEventListener?.('change', paint);
  addEventListener('storage', e => { if (e.key === 'theme' || e.key === null) paint(); });
  addEventListener('beforeprint', () => { printing = true; paint(); });
  addEventListener('afterprint', () => { printing = false; paint(); });
})();
