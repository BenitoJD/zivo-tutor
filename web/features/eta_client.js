/* ETA async client for Zivo web UI (single unconditional execution path). */
(function () {
  function sleep(ms, signal) {
    return new Promise(function (resolve, reject) {
      if (signal && signal.aborted) {
        reject(new DOMException("Aborted", "AbortError"));
        return;
      }
      var timer = setTimeout(function () {
        if (signal && onAbort) signal.removeEventListener("abort", onAbort);
        resolve();
      }, ms);
      var onAbort = null;
      if (signal) {
        onAbort = function () {
          clearTimeout(timer);
          reject(new DOMException("Aborted", "AbortError"));
        };
        signal.addEventListener("abort", onAbort, { once: true });
      }
    });
  }

  async function pollJob(jobId, opts) {
    opts = opts || {};
    var intervalMs = Math.max(100, Number(opts.intervalMs) || 350);
    var timeoutMs = Math.max(1000, Number(opts.timeoutMs) || 180000);
    var deadline = Date.now() + timeoutMs;
    var signal = opts.signal;
    while (Date.now() < deadline) {
      var res = await fetch("/api/eta/jobs/" + encodeURIComponent(jobId), {
        credentials: "same-origin",
        cache: "no-store",
        signal: signal
      });
      var body = await res.json().catch(function () { return {}; });
      if (!res.ok || !body || !body.ok || !body.job) {
        throw new Error((body && body.error) || ("ETA job lookup failed (" + res.status + ")"));
      }
      var status = body.job.status;
      if (status === "succeeded" || status === "failed" || status === "cancelled") {
        return body.job;
      }
      await sleep(intervalMs, signal);
    }
    throw new Error("Timed out waiting for background job");
  }

  async function pollExecution(execId, opts) {
    opts = opts || {};
    var intervalMs = Math.max(150, Number(opts.intervalMs) || 500);
    var timeoutMs = Math.max(1000, Number(opts.timeoutMs) || 300000);
    var deadline = Date.now() + timeoutMs;
    var signal = opts.signal;
    while (Date.now() < deadline) {
      var res = await fetch("/api/eta/executions/" + encodeURIComponent(execId), {
        credentials: "same-origin",
        cache: "no-store",
        signal: signal
      });
      var body = await res.json().catch(function () { return {}; });
      if (!res.ok || !body || !body.ok || !body.execution) {
        throw new Error((body && body.error) || ("ETA execution lookup failed (" + res.status + ")"));
      }
      var status = body.execution.status;
      if (status === "succeeded" || status === "failed" || status === "partial_failed" || status === "cancelled") {
        return body;
      }
      await sleep(intervalMs, signal);
    }
    throw new Error("Timed out waiting for background workflow");
  }

  async function ttsAsync(payload, opts) {
    opts = opts || {};
    var res = await fetch("/api/tts/async", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
      signal: opts.signal
    });
    var d = await res.json().catch(function () { return {}; });
    if (res.status === 200 && d && d.ok && d.audio_b64) {
      return { ok: true, status: 200, data: d };
    }
    if (res.status !== 202 || !d || !d.job_id || !d.key) {
      return { ok: false, status: res.status, data: d || {} };
    }
    var job = await pollJob(d.job_id, opts);
    if (job.status !== "succeeded") {
      return { ok: false, status: 503, data: { ok: false, error: job.error || "Voice synthesis failed" } };
    }
    var audioRes = await fetch(d.audio_url || ("/api/tts?key=" + encodeURIComponent(d.key)), {
      credentials: "same-origin",
      cache: "no-store",
      signal: opts.signal
    });
    var audioData = await audioRes.json().catch(function () { return {}; });
    return { ok: !!audioRes.ok, status: audioRes.status, data: audioData || {} };
  }

  async function chatAsync(reqBody, handlers, opts) {
    handlers = handlers || {};
    opts = opts || {};
    var signal = opts.signal;
    var submitBody = Object.assign({}, reqBody || {}, { full: true });
    var submitRes = await fetch("/api/chat/async", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(submitBody),
      signal: signal
    });
    var submitData = await submitRes.json().catch(function () { return {}; });
    if (!submitRes.ok || !submitData || !submitData.turn_id) {
      return { ok: false, status: submitRes.status || 500, j: submitData || { ok: false, error: "Could not enqueue chat turn" } };
    }
    var turnId = submitData.turn_id;
    var baseUrl = submitData.stream_url || ("/api/chat/events?turn_id=" + encodeURIComponent(turnId));
    var lastSeq = 0;
    var maxReconnects = Math.max(0, Number(opts.maxReconnects !== undefined ? opts.maxReconnects : 3));
    var attempt = 0;

    while (attempt <= maxReconnects) {
      var sep = baseUrl.indexOf("?") === -1 ? "?" : "&";
      var url = baseUrl + sep + "after=" + encodeURIComponent(String(lastSeq));
      var headers = { "Accept": "text/event-stream" };
      if (lastSeq > 0) headers["Last-Event-ID"] = String(lastSeq);
      var evRes;
      try {
        evRes = await fetch(url, { credentials: "same-origin", cache: "no-store", headers: headers, signal: signal });
      } catch (err) {
        if (signal && signal.aborted) throw err;
        attempt += 1;
        if (attempt > maxReconnects) throw err;
        await sleep(300 * attempt, signal);
        continue;
      }
      if (!evRes.ok || !evRes.body || typeof evRes.body.getReader !== "function") {
        var errJson = await evRes.json().catch(function () { return {}; });
        return { ok: false, status: evRes.status || 502, j: errJson || { ok: false, error: "Chat event stream failed" } };
      }

      var reader = evRes.body.getReader();
      var decoder = new TextDecoder("utf-8");
      var buffer = "", eventName = "", eventId = "", dataLines = [];
      var finalPayload = null, errorPayload = null, errorStatus = 500;

      function dispatchEvent() {
        if (!dataLines.length && !eventName) return;
        if (eventId) {
          var parsedId = Number(eventId);
          if (isFinite(parsedId) && parsedId > lastSeq) lastSeq = parsedId;
        }
        var payload = {};
        if (dataLines.length) {
          try { payload = JSON.parse(dataLines.join("\n")); } catch (e) { payload = {}; }
        }
        if (eventName === "answer") {
          if (handlers.onAnswer) { try { handlers.onAnswer(payload); } catch (e) {} }
        } else if (eventName === "phase") {
          if (handlers.onPhase && payload && payload.phase) { try { handlers.onPhase(payload.phase); } catch (e) {} }
        } else if (eventName === "done") {
          finalPayload = payload;
        } else if (eventName === "error") {
          errorStatus = Number(payload && payload.status) || 500;
          var inner = payload && payload.payload;
          errorPayload = (inner && typeof inner === "object") ? inner : { ok: false, error: (payload && payload.error) || "Could not finish the reply." };
        }
        eventName = ""; eventId = ""; dataLines = [];
      }

      function consumeLine(line) {
        if (line.endsWith("\r")) line = line.slice(0, -1);
        if (!line) { dispatchEvent(); return; }
        if (line.charAt(0) === ":") return;
        if (line.indexOf("id:") === 0) eventId = line.slice(3).trim();
        else if (line.indexOf("event:") === 0) eventName = line.slice(6).trim();
        else if (line.indexOf("data:") === 0) dataLines.push(line.slice(5).replace(/^ /, ""));
      }

      try {
        while (true) {
          var part = await reader.read();
          if (part.done) break;
          buffer += decoder.decode(part.value, { stream: true });
          var idx;
          while ((idx = buffer.indexOf("\n")) !== -1) {
            consumeLine(buffer.slice(0, idx));
            buffer = buffer.slice(idx + 1);
          }
        }
        buffer += decoder.decode();
        if (buffer) consumeLine(buffer);
        dispatchEvent();
      } catch (readErr) {
        if (signal && signal.aborted) throw readErr;
      } finally {
        try { reader.releaseLock(); } catch (e) {}
      }

      if (errorPayload) return { ok: false, status: errorStatus, j: errorPayload };
      if (finalPayload) return { ok: true, status: 200, j: finalPayload };
      attempt += 1;
      if (attempt <= maxReconnects) await sleep(300 * attempt, signal);
    }

    return { ok: false, status: 502, j: { ok: false, error: "The connection ended before Zivo finished replying. Please try again." } };
  }

  async function oralRecallGradeAsync(payload, opts) {
    var res = await fetch("/api/oral_recall/grade/async", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
    var d = await res.json().catch(function () { return {}; });
    if (!res.ok || !d || !d.job_id) throw new Error((d && d.error) || "Oral recall submission failed");
    return pollJob(d.job_id, opts);
  }

  async function researchDeep(payload, opts) {
    var res = await fetch("/api/research/deep", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
    var d = await res.json().catch(function () { return {}; });
    if (!res.ok || !d || !d.execution_id) throw new Error((d && d.error) || "Deep research submission failed");
    return pollExecution(d.execution_id, opts);
  }

  async function llmTaskAsync(task, params, opts) {
    var res = await fetch("/api/llm/async", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task: task, params: params || {} })
    });
    var d = await res.json().catch(function () { return {}; });
    if (!res.ok || !d || !d.job_id) throw new Error((d && d.error) || "Background task submission failed");
    return pollJob(d.job_id, opts);
  }

  async function blogPublishAsync(payload, opts) {
    var res = await fetch("/api/blog/publish/async", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
    var d = await res.json().catch(function () { return {}; });
    if (!res.ok || !d || !d.job_id) throw new Error((d && d.error) || "Blog publish submission failed");
    return pollJob(d.job_id, opts);
  }

  async function documentsFromUrlAsync(payload, opts) {
    var res = await fetch("/api/documents/from_url/async", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
    var d = await res.json().catch(function () { return {}; });
    if (!res.ok || !d || !d.job_id) {
      return { ok: false, status: res.status || 500, data: d || {} };
    }
    var job = await pollJob(d.job_id, opts);
    if (job.status !== "succeeded" || !job.result) {
      return { ok: false, status: 502, data: { ok: false, error: job.error || "Could not add that link." } };
    }
    return {
      ok: !!job.result.ok,
      status: Number(job.result.status) || (job.result.ok ? 200 : 500),
      data: job.result.response || {}
    };
  }

  async function opsTaskAsync(task, params, opts) {
    var res = await fetch("/api/ops/async", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task: task, params: params || {} })
    });
    var d = await res.json().catch(function () { return {}; });
    if (!res.ok || !d || !d.job_id) throw new Error((d && d.error) || "Background operation failed");
    var job = await pollJob(d.job_id, opts);
    return {
      ok: !!(job.result && job.result.ok),
      status: (job.result && Number(job.result.status)) || (job.status === "succeeded" ? 200 : 500),
      data: (job.result && job.result.response) || { ok: false, error: job.error || "Operation failed" }
    };
  }

  async function asrAsync(payload, opts) {
    var res = await fetch("/api/asr/async", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
    var d = await res.json().catch(function () { return {}; });
    if (!res.ok || !d || !d.execution_id) throw new Error((d && d.error) || "Audio transcription submission failed");
    return pollExecution(d.execution_id, opts);
  }

  async function llmCall(task, params, opts) {
    try {
      var job = await llmTaskAsync(task, params, opts);
      return {
        ok: !!(job && job.result && job.result.ok),
        status: (job && job.result && Number(job.result.status)) || (job && job.status === "succeeded" ? 200 : 500),
        data: (job && job.result && job.result.response) || { ok: false, error: (job && job.error) || "Background task failed" }
      };
    } catch (err) {
      return { ok: false, status: 500, data: { ok: false, error: (err && err.message) || "Background task failed" } };
    }
  }

  window.ZivoEta = {
    pollJob: pollJob,
    pollExecution: pollExecution,
    ttsAsync: ttsAsync,
    chatAsync: chatAsync,
    oralRecallGradeAsync: oralRecallGradeAsync,
    researchDeep: researchDeep,
    llmTaskAsync: llmTaskAsync,
    llmCall: llmCall,
    blogPublishAsync: blogPublishAsync,
    documentsFromUrlAsync: documentsFromUrlAsync,
    opsTaskAsync: opsTaskAsync,
    asrAsync: asrAsync
  };
})();
