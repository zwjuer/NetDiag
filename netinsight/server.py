import io
import json
from queue import Queue
from threading import Thread

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool

from web import Api, ROOT
import replay

from campus_access import configure_access

app = FastAPI(title="NetInsight")
configure_access(app)

class LocalApi(Api):
    def __init__(self, path, headers, body):
        from email.message import Message
        self.path = path
        self.headers = Message()
        for key, value in headers.items():
            self.headers[key] = value
        self.rfile = io.BytesIO(body)

    def send(self, code, data, mime="application/json"):
        self.result = (JSONResponse(data, status_code=code) if mime == "application/json"
                       else Response(data, status_code=code, media_type=mime))
        return self.result

@app.get("/api/replay")
def list_replay():
    return replay.catalog()

@app.get("/api/replay/{case_id}")
def replay_preview(case_id: str):
    case = replay.load().get(case_id)
    if case is None:
        return JSONResponse({"error":"回放案例不存在"}, status_code=404)
    return {key:case[key] for key in ("name","source","topology","observations","original_entry") if key in case}
replay_app = FastAPI(title="NetInsight Replay")
replay_app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:8015"],
                          allow_methods=["POST"], allow_headers=["Content-Type"])

@app.post("/api/replay/{case_id}/stream")
@replay_app.post("/api/replay/{case_id}/stream")
def stream_replay(case_id: str, body: dict):
    queue = Queue()

    def run():
        try:
            result = replay.diagnose_case(case_id, body, lambda item: queue.put({"event":item}))
            queue.put({"result":result})
        except KeyError:
            queue.put({"error":"回放案例不存在"})
        except (ValueError, RuntimeError) as exc:
            queue.put({"error":str(exc)})
        finally:
            queue.put(None)

    def frames():
        Thread(target=run, daemon=True).start()
        while (frame := queue.get()) is not None:
            yield json.dumps(frame, ensure_ascii=False) + "\n"

    return StreamingResponse(frames(), media_type="application/x-ndjson",
                             headers={"Cache-Control":"no-store"})

@app.post("/api/replay/{case_id}")
def diagnose_replay(case_id: str, body: dict):
    try:
        return replay.diagnose_case(case_id, body)
    except KeyError:
        return JSONResponse({"error":"回放案例不存在"}, status_code=404)
    except (ValueError, RuntimeError) as error:
        return JSONResponse({"error":str(error)}, status_code=422)

@app.post("/api/replay/{case_id}/report")
def replay_report(case_id: str, body: dict):
    case = replay.load().get(case_id)
    if case is None:
        return JSONResponse({"error":"回放案例不存在"}, status_code=404)
    try:
        return replay.analyze_report(case_id, body.get("run_id"))
    except KeyError as error:
        return JSONResponse({"error":str(error.args[0])}, status_code=404)
    except ValueError as error:
        return JSONResponse({"error":str(error)}, status_code=422)
    except (OSError, RuntimeError):
        return JSONResponse({"error":"模型服务暂不可用，请稍后重试。"}, status_code=503)

@app.api_route("/api/{path:path}", methods=["GET","POST"])
async def lab_api(path: str, request: Request):
    body = await request.body()
    if len(body) > 6144:
        return JSONResponse({"error":"请求过长"}, status_code=413)
    handler = LocalApi("/api/"+path, request.headers, body)
    await run_in_threadpool(handler.do_GET if request.method=="GET" else handler.do_POST)
    return handler.result

@app.get("/")
def index():
    return Response((ROOT/"static"/"index.html").read_bytes(), media_type="text/html")

app.mount("/static", StaticFiles(directory=ROOT/"static"), name="static")



