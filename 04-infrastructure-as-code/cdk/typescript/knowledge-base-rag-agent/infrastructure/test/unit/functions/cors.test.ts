import { allowedOrigins, corsHeaders } from '../../../src/functions/chat/cors';

describe('chat API CORS headers', () => {
  it('sends none by default, whatever the request origin', () => {
    expect(corsHeaders({ Origin: 'https://evil.example' }, allowedOrigins(''))).toEqual({});
    expect(corsHeaders({}, allowedOrigins(undefined))).toEqual({});
  });

  it('echoes only an exactly configured origin, never a wildcard', () => {
    const allowed = allowedOrigins(' https://app.example.com ,http://localhost:3000');
    expect(corsHeaders({ origin: 'https://app.example.com' }, allowed)).toEqual({
      'Access-Control-Allow-Origin': 'https://app.example.com',
      Vary: 'Origin',
    });
    expect(corsHeaders({ Origin: 'https://app.example.com.evil.example' }, allowed)).toEqual({});
    expect(JSON.stringify(corsHeaders({ Origin: 'http://localhost:3000' }, allowed))).not.toContain(
      '*'
    );
  });
});
