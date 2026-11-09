/* POST + fetch SSE transport. Handles UTF-8/chunk/frame boundaries independently. */
(function (root) {
  async function consume(reader, onEvent) {
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    function drain(final = false) {
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const frame = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const data = frame.split(/\r?\n/).filter(line => line.startsWith('data:'))
          .map(line => line.slice(5).replace(/^ /, '')).join('\n');
        if (data) onEvent(JSON.parse(data));
      }
      if (final && buffer.trim() && !buffer.trim().startsWith(':')) {
        throw new Error('回复流意外中断，请重试。');
      }
    }
    try {
      while (true) {
        const { value, done } = await reader.read();
        buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
        drain(done);
        if (done) break;
      }
    } finally {
      reader.releaseLock();
    }
  }
  root.LedgerSSE = { consume };
})(globalThis);
