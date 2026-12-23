import { ownImage } from '../ownImage';

test('uploaded and same-site pictures pass, other servers do not', () => {
  for (const ok of ['data:image/png;base64,AAAA', '/api/chat-images/user/3?v=abc', 'blob:http://localhost/1', `${window.location.origin}/a.png`]) {
    expect(ownImage(ok)).toBe(ok);
  }
  for (const bad of ['https://other.example/p.gif', '//other.example/p.gif', '/\\other.example/p.gif', ' https://other.example/p', '', null, undefined, 5]) {
    expect(ownImage(bad)).toBeNull();
  }
});
