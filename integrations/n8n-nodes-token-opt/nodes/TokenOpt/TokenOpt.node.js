'use strict';
/**
 * n8n community node for token-opt: count tokens, estimate cost, and
 * deterministically compress text/docs/data BEFORE sending them to an LLM.
 *
 * Self-hosted n8n only: the node shells out to the `token-opt` CLI, which
 * must be installed on the n8n host (see README + bundled Dockerfile).
 */
const { runTokenOpt } = require('./runner');

// n8n provides this at runtime; fall back to Error so the module stays
// loadable (and testable) outside an n8n installation.
let NodeOperationError;
try {
  ({ NodeOperationError } = require('n8n-workflow'));
} catch {
  NodeOperationError = Error;
}

class TokenOpt {
  constructor() {
    this.description = {
      displayName: 'token-opt',
      name: 'tokenOpt',
      icon: 'file:tokenOpt.svg',
      group: ['transform'],
      version: 1,
      subtitle: '={{$parameter["operation"]}}',
      description:
        'Locally & deterministically compress content, count tokens, and estimate LLM cost before sending to any model',
      defaults: { name: 'token-opt' },
      inputs: ['main'],
      outputs: ['main'],
      properties: [
        {
          displayName: 'Operation',
          name: 'operation',
          type: 'options',
          noDataExpression: true,
          default: 'compress',
          options: [
            { name: 'Compress', value: 'compress', action: 'Compress content', description: 'Deterministically shrink text/docs/data before an LLM call' },
            { name: 'Count Tokens', value: 'count', action: 'Count tokens' },
            { name: 'Estimate Cost', value: 'cost', action: 'Estimate cost' },
          ],
        },
        {
          displayName: 'Compression Mode',
          name: 'mode',
          type: 'options',
          default: 'auto',
          displayOptions: { show: { operation: ['compress'] } },
          options: [
            { name: 'Auto-Detect', value: 'auto', description: 'Detect the content type and route to the right compressor' },
            { name: 'Document (PDF/DOCX/HTML)', value: 'doc' },
            { name: 'Data (JSON → TOON)', value: 'data' },
            { name: 'Source Code', value: 'code' },
            { name: 'Email Thread', value: 'email' },
            { name: 'Transcript (SRT/VTT)', value: 'transcript' },
            { name: 'Prose Summary (LOSSY)', value: 'generic', description: 'Extractive summary — drops sentences, opt-in' },
          ],
        },
        {
          displayName: 'Input Source',
          name: 'inputSource',
          type: 'options',
          default: 'text',
          options: [
            { name: 'Text Field', value: 'text' },
            { name: 'Binary Property', value: 'binary', description: 'Use a binary file from a previous node (e.g. a downloaded PDF)' },
          ],
        },
        {
          displayName: 'Text',
          name: 'text',
          type: 'string',
          typeOptions: { rows: 4 },
          default: '',
          displayOptions: { show: { inputSource: ['text'] } },
          description: 'The content to process (use an expression to pass data from a previous node)',
        },
        {
          displayName: 'Binary Property',
          name: 'binaryProperty',
          type: 'string',
          default: 'data',
          displayOptions: { show: { inputSource: ['binary'] } },
          description: 'Name of the binary property that holds the file',
        },
        {
          displayName: 'Model',
          name: 'model',
          type: 'string',
          default: 'gpt-4o',
          description: 'Tokenizer/pricing target: gpt-4o, claude, gemini, llama, ... (offline Claude counts are estimates)',
        },
        {
          displayName: 'Options',
          name: 'options',
          type: 'collection',
          placeholder: 'Add option',
          default: {},
          options: [
            { displayName: 'Compare Models (Cost)', name: 'compare', type: 'string', default: '', description: 'Comma list, e.g. claude,gpt-4o,gemini' },
            { displayName: 'Monthly Queries (Cost)', name: 'monthlyQueries', type: 'number', default: 0 },
            { displayName: 'Data Format', name: 'format', type: 'options', default: 'toon', options: [{ name: 'TOON', value: 'toon' }, { name: 'CSV', value: 'csv' }] },
            { displayName: 'Doc Backend', name: 'backend', type: 'options', default: 'markitdown', options: [{ name: 'MarkItDown (MIT)', value: 'markitdown' }, { name: 'PyMuPDF (AGPL-3.0)', value: 'pymupdf' }] },
            { displayName: 'Strip Bibliography (Doc)', name: 'stripBibliography', type: 'boolean', default: false },
            { displayName: 'Skeleton (Code)', name: 'skeleton', type: 'boolean', default: false, description: 'Whether to keep signatures only and drop bodies (LOSSY)' },
            { displayName: 'Rename Identifiers (Code)', name: 'rename', type: 'boolean', default: false, description: 'Whether to shorten local identifiers with a reversible map (Python)' },
            { displayName: 'Language (Code)', name: 'lang', type: 'string', default: '', description: 'Force the language, e.g. python — needed for raw text input' },
            { displayName: 'Keep Quotes (Email)', name: 'keepQuotes', type: 'boolean', default: false },
            { displayName: 'Summary (Transcript)', name: 'summary', type: 'boolean', default: false },
            { displayName: 'Ratio (Summary/Generic)', name: 'ratio', type: 'number', default: 0.3 },
            { displayName: 'Use Provider API (Exact Counts)', name: 'useApi', type: 'boolean', default: false, description: 'Whether to call the provider API for exact counts — requires e.g. ANTHROPIC_API_KEY in the n8n environment' },
            { displayName: 'Executable Path', name: 'executablePath', type: 'string', default: 'token-opt', description: 'Full path to the token-opt binary if it is not on PATH' },
            { displayName: 'Timeout (Ms)', name: 'timeoutMs', type: 'number', default: 120000 },
          ],
        },
      ],
    };
  }

  async execute() {
    const items = this.getInputData();
    const returnData = [];

    for (let i = 0; i < items.length; i++) {
      try {
        const operation = this.getNodeParameter('operation', i);
        const inputSource = this.getNodeParameter('inputSource', i);
        const model = this.getNodeParameter('model', i);
        const options = this.getNodeParameter('options', i, {});
        const mode = operation === 'compress' ? this.getNodeParameter('mode', i) : undefined;

        let input;
        if (inputSource === 'binary') {
          const prop = this.getNodeParameter('binaryProperty', i);
          input = await this.helpers.getBinaryDataBuffer(i, prop);
        } else {
          input = Buffer.from(String(this.getNodeParameter('text', i)), 'utf-8');
        }

        const result = await runTokenOpt(
          { operation, mode, model, ...options },
          input,
        );

        returnData.push({
          json: result,
          pairedItem: { item: i },
        });
      } catch (error) {
        if (this.continueOnFail()) {
          returnData.push({ json: { error: error.message }, pairedItem: { item: i } });
          continue;
        }
        throw new NodeOperationError(this.getNode ? this.getNode() : undefined, error, { itemIndex: i });
      }
    }

    return [returnData];
  }
}

module.exports = { TokenOpt };
