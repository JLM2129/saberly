import { test } from 'node:test';
import assert from 'node:assert/strict';
import { requestAuthorizedJson } from './authorizedJson.js';

const jsonResponse = (status, body) => new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
});

const htmlResponse = (status) => new Response('<!DOCTYPE html><html><body>Server error</body></html>', {
    status,
    headers: { 'Content-Type': 'text/html' },
});

async function assertRejectsKind(promise, kind) {
    await assert.rejects(promise, (err) => {
        assert.equal(err.kind, kind);
        return true;
    });
}

test('devuelve el JSON y envía el token como Bearer', async () => {
    let seenHeaders;
    const fetchImpl = async (_url, opts) => {
        seenHeaders = opts.headers;
        return jsonResponse(200, { total: 3 });
    };
    const data = await requestAuthorizedJson('/x/', { token: 'abc', fetchImpl });
    assert.deepEqual(data, { total: 3 });
    assert.equal(seenHeaders.Authorization, 'Bearer abc');
});

test('403 con body.error usa el mensaje del backend', async () => {
    const fetchImpl = async () => jsonResponse(403, { error: 'Tu cuenta de docente no tiene una institución asignada.' });
    await assert.rejects(requestAuthorizedJson('/x/', { fetchImpl }), (err) => {
        assert.equal(err.kind, 'forbidden');
        assert.equal(err.status, 403);
        assert.equal(err.message, 'Tu cuenta de docente no tiene una institución asignada.');
        return true;
    });
});

test('403 sin JSON usa un mensaje genérico de autorización', async () => {
    const fetchImpl = async () => htmlResponse(403);
    await assert.rejects(requestAuthorizedJson('/x/', { fetchImpl }), (err) => {
        assert.equal(err.kind, 'forbidden');
        assert.match(err.message, /autorización/);
        return true;
    });
});

test('500 con cuerpo HTML se clasifica como server sin mostrar HTML', async () => {
    const fetchImpl = async () => htmlResponse(500);
    await assert.rejects(requestAuthorizedJson('/x/', { fetchImpl }), (err) => {
        assert.equal(err.kind, 'server');
        assert.equal(err.status, 500);
        assert.ok(!err.message.includes('<'));
        return true;
    });
});

test('200 con cuerpo no JSON se clasifica como invalid', async () => {
    const fetchImpl = async () => htmlResponse(200);
    await assertRejectsKind(requestAuthorizedJson('/x/', { fetchImpl }), 'invalid');
});

test('error de conexión se clasifica como network', async () => {
    const fetchImpl = async () => { throw new TypeError('Failed to fetch'); };
    await assertRejectsKind(requestAuthorizedJson('/x/', { fetchImpl }), 'network');
});

test('petición colgada se cancela por timeout', async () => {
    let aborted = false;
    const fetchImpl = (_url, opts) => new Promise((_resolve, reject) => {
        opts.signal.addEventListener('abort', () => {
            aborted = true;
            reject(new DOMException('aborted', 'AbortError'));
        });
    });
    await assertRejectsKind(requestAuthorizedJson('/x/', { fetchImpl, timeoutMs: 20 }), 'timeout');
    assert.equal(aborted, true);
});

test('cuerpo que no termina de leerse también produce timeout', async () => {
    const fetchImpl = async (_url, opts) => ({
        ok: true,
        status: 200,
        json: () => new Promise((_resolve, reject) => {
            opts.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
        }),
    });
    await assertRejectsKind(requestAuthorizedJson('/x/', { fetchImpl, timeoutMs: 20 }), 'timeout');
});
