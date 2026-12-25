import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

const origin = 'http://localhost:5173';
const localAPI = 'http://localhost:8000/api/v1';

export default defineConfig(({ command, mode, isPreview }) => {
  const env = loadEnv(mode, '.', [
    'BANKRISK_DEMO_',
    'NODE_ENV',
    'VITE_API_URL',
  ]);
  const enabled =
    command === 'serve' &&
    !isPreview &&
    mode === 'development' &&
    env.NODE_ENV !== 'production' &&
    env.BANKRISK_DEMO_ENABLED === '1';
  const email = env.BANKRISK_DEMO_EMAIL;
  const password = env.BANKRISK_DEMO_PASSWORD;
  if (
    enabled &&
    (!email ||
      !password ||
      (env.VITE_API_URL && env.VITE_API_URL.replace(/\/$/, '') !== localAPI))
  ) {
    throw new Error(
      'Local demo requires a viewer credential and the default local API.'
    );
  }

  return {
    define: { __BANKRISK_DEMO__: JSON.stringify(enabled) },
    plugins: [
      react(),
      ...(enabled
        ? [
            {
              name: 'bankrisk-local-demo',
              configureServer(server) {
                if (
                  server.config.server.host !== 'localhost' ||
                  server.config.server.port !== 5173 ||
                  !server.config.server.strictPort
                ) {
                  throw new Error(
                    'BankRisk demo requires a localhost-only server on port 5173.'
                  );
                }
                server.middlewares.use(async (req, res, next) => {
                  if (req.url !== '/__bankrisk_demo/session') return next();
                  res.setHeader('Cache-Control', 'no-store');
                  const loopback = [
                    '127.0.0.1',
                    '::1',
                    '::ffff:127.0.0.1',
                  ].includes(req.socket.remoteAddress ?? '');
                  if (
                    req.method !== 'POST' ||
                    !loopback ||
                    req.headers.host !== 'localhost:5173' ||
                    req.headers.origin !== origin
                  ) {
                    res.writeHead(403).end();
                    return;
                  }
                  try {
                    const login = await fetch(`${localAPI}/auth/login`, {
                      method: 'POST',
                      redirect: 'error',
                      signal: AbortSignal.timeout(5000),
                      headers: { 'Content-Type': 'application/json' },
                      body: JSON.stringify({ email, password }),
                    });
                    const user = login.ok ? await login.json() : null;
                    const cookies = login.headers.getSetCookie();
                    if (
                      user?.role !== 'viewer' ||
                      user.is_active !== true ||
                      !cookies.length
                    ) {
                      res.writeHead(403).end();
                      return;
                    }
                    res.writeHead(204, { 'Set-Cookie': cookies }).end();
                  } catch {
                    res.writeHead(503).end();
                  }
                });
              },
            } satisfies import('vite').Plugin,
          ]
        : []),
    ],
  };
});
