'use strict';
/**
 * Pure glue between n8n and the `token-opt` CLI.
 *
 * Kept free of any n8n import so it can be unit- and integration-tested
 * without an n8n runtime: buildArgs() is a pure function, runTokenOpt()
 * spawns the CLI feeding the payload through stdin ('-') and parses the
 * machine-readable --json output.
 */
const { spawn } = require('node:child_process');

/**
 * @typedef {Object} TokenOptRequest
 * @property {'count'|'cost'|'compress'} operation
 * @property {'auto'|'doc'|'data'|'code'|'email'|'transcript'|'generic'} [mode]
 * @property {string} [model]
 * @property {string} [compare]          cost: comma list of models
 * @property {number} [monthlyQueries]   cost
 * @property {string} [format]           data: toon|csv
 * @property {string} [backend]          doc: markitdown|pymupdf
 * @property {boolean} [skeleton]        code
 * @property {boolean} [rename]          code
 * @property {string}  [lang]            code: force language for stdin
 * @property {boolean} [keepQuotes]      email
 * @property {boolean} [summary]         transcript
 * @property {number}  [ratio]           transcript/generic
 * @property {boolean} [stripBibliography] doc
 * @property {boolean} [useApi]          exact provider counts (needs key env)
 * @property {string}  [executablePath]  default 'token-opt'
 * @property {number}  [timeoutMs]       default 120000
 */

/** Build the CLI argv (without the executable) for a request. Pure. */
function buildArgs(req) {
  const model = req.model || 'gpt-4o';
  const args = [];

  if (req.operation === 'count') {
    args.push('count', '-', '--model', model, '--json');
  } else if (req.operation === 'cost') {
    args.push('cost', '-', '--model', model, '--json');
    if (req.compare) args.push('--compare', req.compare);
    if (req.monthlyQueries) args.push('--monthly-queries', String(req.monthlyQueries));
  } else if (req.operation === 'compress') {
    const mode = req.mode || 'auto';
    if (mode === 'auto') {
      args.push('pipe', '-');
    } else {
      args.push('compress', mode, '-');
    }
    args.push('--model', model, '--json', '--quiet');
    if (mode === 'auto' || mode === 'data') {
      if (req.format && req.format !== 'toon') args.push('--format', req.format);
    }
    if (mode === 'doc') {
      if (req.backend && req.backend !== 'markitdown') args.push('--backend', req.backend);
      if (req.stripBibliography) args.push('--strip-bibliography');
    }
    if (mode === 'code' || mode === 'auto') {
      if (req.skeleton) args.push('--skeleton');
      if (req.rename) args.push('--rename');
      if (mode === 'code' && req.lang) args.push('--lang', req.lang);
    }
    if (mode === 'email' || mode === 'auto') {
      if (req.keepQuotes) args.push('--keep-quotes');
    }
    if (mode === 'transcript') {
      if (req.summary) args.push('--summary');
      if (req.ratio) args.push('--ratio', String(req.ratio));
    }
    if (mode === 'generic' && req.ratio) {
      args.push('--ratio', String(req.ratio));
    }
  } else {
    throw new Error(`Unknown operation: ${req.operation}`);
  }

  if (req.useApi) args.push('--api');
  return args;
}

/**
 * Run token-opt with `input` on stdin and return the parsed --json object.
 * Rejects with a descriptive Error (including stderr) on non-zero exit.
 *
 * @param {TokenOptRequest} req
 * @param {Buffer|string} input
 * @returns {Promise<object>}
 */
function runTokenOpt(req, input) {
  const exe = req.executablePath || 'token-opt';
  const args = buildArgs(req);
  const timeoutMs = req.timeoutMs || 120000;

  return new Promise((resolve, reject) => {
    const child = spawn(exe, args, { stdio: ['pipe', 'pipe', 'pipe'] });
    const out = [];
    const err = [];
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      reject(new Error(`token-opt timed out after ${timeoutMs} ms`));
    }, timeoutMs);

    child.stdout.on('data', (d) => out.push(d));
    child.stderr.on('data', (d) => err.push(d));
    child.on('error', (e) => {
      clearTimeout(timer);
      if (e.code === 'ENOENT') {
        reject(new Error(
          `'${exe}' was not found on this host. token-opt must be installed ` +
          `where n8n runs (pip install token-opt) — see the package README.`,
        ));
      } else {
        reject(e);
      }
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      const stderr = Buffer.concat(err).toString('utf-8').trim();
      if (code !== 0) {
        reject(new Error(`token-opt exited with code ${code}: ${stderr || '(no stderr)'}`));
        return;
      }
      const stdout = Buffer.concat(out).toString('utf-8').trim();
      try {
        resolve(JSON.parse(stdout));
      } catch {
        reject(new Error(`token-opt did not return valid JSON. stdout: ${stdout.slice(0, 400)}`));
      }
    });

    child.stdin.on('error', () => { /* EPIPE if the CLI exits early; close handler reports it */ });
    child.stdin.end(input);
  });
}

module.exports = { buildArgs, runTokenOpt };
