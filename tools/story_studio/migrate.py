"""Copy a notebook between browser origins without sending its contents over HTTP."""
import argparse
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OLD = "http://127.0.0.1:8766"
NEW = "http://127.0.0.1:8768"
KEY = "yining.story.v1"

# Neither listener accepts user data. A random path binds both sides to this run.
SCRIPT = """
const src = 'OLD_ORIGIN', dst = 'NEW_ORIGIN', key = 'BOOK_KEY', token = 'RUN_TOKEN';
const keys = [key, key+'.page', key+'.previous', key+'.published'];
const show = text => document.getElementById('message').textContent=text;
if(location.origin===src){
  if(parent !== window){
    try {
      parent.postMessage({token, data:keys.map(k=>localStorage.getItem(k))},dst);
    } catch {parent.postMessage({token},dst);}
  }
} else {
  const frame=document.createElement('iframe');
  frame.hidden=true;
  function finish(text){
    show(text);
    frame.remove();
    fetch('/'+token+'/done',{method:'POST',body:'',referrerPolicy:'no-referrer'}).catch(()=>{});
  }
  window.addEventListener('message',event=>{
    if(event.origin!==src || event.source!==frame.contentWindow || event.data?.token!==token)return;
    try {
      const data=event.data.data;
      if(!data)throw Error();
      if(!data[0])return finish('此浏览器没有旧手记。其他浏览器或用户配置需单独迁移。');
      if(JSON.parse(data[0]).format!==key)throw Error();
      if(keys.some(k=>localStorage.getItem(k)!==null))
        return finish('新地址已有数据，已保留两份。请在「文件」中手动备份和导入。');
      const written=[];
      try {
        keys.forEach((k,i)=>{
          if(data[i]!==null){
            localStorage.setItem(k,data[i]);
            written.push(k);
          }
        });
        if(keys.some((k,i)=>localStorage.getItem(k)!==data[i]))throw Error();
      } catch(e){
        for(const k of written)if(localStorage.getItem(k)===data[keys.indexOf(k)])localStorage.removeItem(k);
        throw e;
      }
      finish('已复制手记和口述记录，原件仍保留。请关闭旧版页面，从 studio.cmd 进入新版。');
    }catch{finish('无法复制。原件未删除，请检查浏览器存储或手动导入。');}
  });
  frame.src=src+'/'+token;
  document.body.append(frame);
}
"""


class Bridge(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def matches(self, suffix=""):
        return (self.headers.get("Host") == self.server.origin[7:]
                and self.path == "/" + self.server.token + suffix)

    def do_GET(self):
        if not self.matches():
            return self.send_error(404)
        script = (SCRIPT.replace("OLD_ORIGIN", OLD).replace("NEW_ORIGIN", NEW)
                  .replace("RUN_TOKEN", self.server.token).replace("BOOK_KEY", KEY))
        html = ('<!doctype html><meta charset="utf-8"><title>以寧 · 迁移手记</title>'
                '<body style="font:18px sans-serif;margin:10%;background:#fcf9f4;color:#612638">'
                '<h2>以寧 · 迁移手记</h2><p id="message">正在本机复制，请保持此页打开…</p>'
                f'<script>{script}</script>').encode()
        self.send_response(200)
        ancestor = NEW if self.server.origin == OLD else "'none'"
        self.send_header("Content-Security-Policy", f"frame-ancestors {ancestor}; frame-src {OLD}; connect-src 'self'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "text/html;charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)

    def do_POST(self):
        if (self.server.origin != NEW or not self.matches("/done") or self.headers.get("Origin") != NEW
                or self.headers.get("Content-Length") != "0"):
            return self.send_error(403)
        self.send_response(204)
        self.end_headers()
        self.server.done.set()


class Listener(ThreadingHTTPServer):
    allow_reuse_address = False


def run(opener=webbrowser.open, timeout=90):
    token, done = secrets.token_urlsafe(32), threading.Event()
    with Listener(("127.0.0.1", 8766), Bridge) as old, Listener(("127.0.0.1", 8768), Bridge) as new:
        for srv, url in ((old, OLD), (new, NEW)):
            srv.token, srv.origin, srv.done = token, url, done
            threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            opener(NEW + "/" + token)
            if not done.wait(timeout):
                raise TimeoutError("Migration page timed out")
        finally:
            old.shutdown()
            new.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome")
    args = parser.parse_args()
    try:
        run(webbrowser.BackgroundBrowser(args.chrome).open if args.chrome else webbrowser.open)
    except OSError:
        raise SystemExit("请先关闭识别服务和创作台，确认浏览器可用后重试。原稿保留。")
