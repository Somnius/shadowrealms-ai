import { act, renderHook, waitFor } from '@testing-library/react';
import { readSeen, seenParam, useRoomMessages, writeSeen } from '../useRoomMessages';

const ok = (data) => ({ ok: true, status: 200, data });

test('fetchSince called while a fetch is running re-runs once it finishes (nothing is missed)', async () => {
  const gates = [];
  const api = jest.fn((path) => {
    if (path.includes('recent=1')) return Promise.resolve(ok([{ id: 1, content: 'a' }]));
    return new Promise((resolve) => gates.push(resolve));
  });
  const { result } = renderHook(() => useRoomMessages({ api, campaignId: 3, locationId: 7, userId: 1 }));
  await waitFor(() => expect(result.current.status).toBe('ready'));

  let first;
  act(() => {
    first = result.current.fetchSince();
  });
  // Two more events while the first fetch is still in flight: only one extra fetch afterwards.
  act(() => {
    result.current.fetchSince();
    result.current.fetchSince();
  });
  expect(gates).toHaveLength(1);
  expect(api.mock.calls[api.mock.calls.length - 1][0]).toContain('since_id=1');

  await act(async () => {
    gates[0](ok([{ id: 2, content: 'b' }]));
  });
  await waitFor(() => expect(gates).toHaveLength(2));
  // The re-run asks only for rows after what the first fetch brought.
  expect(api.mock.calls[api.mock.calls.length - 1][0]).toContain('since_id=2');
  await act(async () => {
    gates[1](ok([{ id: 3, content: 'c' }]));
    await first;
  });
  await waitFor(() => expect(result.current.messages.map((m) => m.id)).toEqual([1, 2, 3]));
  expect(gates).toHaveLength(2);
});

test('browser read state is kept per user', () => {
  localStorage.clear();
  writeSeen(1, 3, 7, 50);
  expect(readSeen(1, 3, 7)).toBe(50);
  expect(readSeen(2, 3, 7)).toBe(0);
  expect(localStorage.getItem('sr_seen_1_3_7')).toBe('50');
  expect(seenParam(2, 3, [{ id: 7 }])).toBe('7:0');
});

test('rows of the room that was left are not added to the open one', async () => {
  const api = jest.fn((path) => Promise.resolve(ok(path.includes('/locations/8') ? [{ id: 20, location_id: 8 }] : [{ id: 1, location_id: 7 }])));
  const { result, rerender } = renderHook(({ loc }) => useRoomMessages({ api, campaignId: 3, locationId: loc, userId: 1 }), { initialProps: { loc: 7 } });
  await waitFor(() => expect(result.current.status).toBe('ready'));
  act(() => result.current.addOptimistic({ client_id: 'c1', temp: true, location_id: 7 }));
  rerender({ loc: 8 });
  await waitFor(() => expect(result.current.messages.map((m) => m.id)).toEqual([20]));
  // the send and the Storyteller's reply from room 7 finish now
  act(() => {
    result.current.resolveOptimistic('c1', { id: 900, location_id: 7 });
    result.current.appendMessages([{ id: 901, location_id: 7 }, { id: 21, location_id: 8 }]);
    result.current.settleRemoval([5], [{ id: 5, location_id: 7 }]);
  });
  expect(result.current.messages.map((m) => m.id)).toEqual([20, 21]);
});

test('a room that failed to load loads again on the next live update', async () => {
  let up = false;
  const api = jest.fn(async (path) => {
    if (!up) return { ok: false, status: 503, data: {} };
    return ok(path.includes('recent=1') ? [{ id: 5, location_id: 7 }] : []);
  });
  const { result } = renderHook(() => useRoomMessages({ api, campaignId: 3, locationId: 7, userId: 1 }));
  await waitFor(() => expect(result.current.status).toBe('error'));
  up = true;
  await act(async () => {
    await result.current.fetchSince();
  });
  await waitFor(() => expect(result.current.status).toBe('ready'));
  expect(result.current.messages.map((m) => m.id)).toEqual([5]);
});

test('a message that arrives while the room is still loading is kept', async () => {
  let readState;
  let pages = 0;
  const api = jest.fn((path) => {
    if (path.includes('read-state')) return new Promise((resolve) => (readState = resolve));
    pages += 1;
    // the first page was read before message 11 was saved
    return Promise.resolve(ok(pages === 1 ? [{ id: 10, location_id: 7 }] : [{ id: 10, location_id: 7 }, { id: 11, location_id: 7 }]));
  });
  const { result } = renderHook(() => useRoomMessages({ api, campaignId: 3, locationId: 7, characterId: 4, userId: 1 }));
  await waitFor(() => expect(readState).toBeDefined());
  await act(async () => {
    await result.current.fetchSince();
  });
  await act(async () => {
    readState(ok({ first_unread_message_id: null, last_read_message_id: 10 }));
  });
  await waitFor(() => expect(result.current.status).toBe('ready'));
  expect(result.current.messages.map((m) => m.id)).toEqual([10, 11]);
});

test('a fetch still running for the room that was left does not hold back the new room', async () => {
  let slowA;
  const api = jest.fn((path) => {
    if (path.includes('recent=1')) return Promise.resolve(ok(path.includes('/locations/8') ? [{ id: 20, location_id: 8 }] : [{ id: 1, location_id: 7 }]));
    if (path.includes('/locations/7')) return new Promise((resolve) => (slowA = resolve));
    return Promise.resolve(ok([{ id: 21, location_id: 8 }]));
  });
  const { result, rerender } = renderHook(({ loc }) => useRoomMessages({ api, campaignId: 3, locationId: loc, userId: 1 }), { initialProps: { loc: 7 } });
  await waitFor(() => expect(result.current.status).toBe('ready'));
  act(() => {
    result.current.fetchSince();
  });
  rerender({ loc: 8 });
  await waitFor(() => expect(result.current.messages.map((m) => m.id)).toEqual([20]));
  await act(async () => {
    await result.current.fetchSince();
  });
  expect(result.current.messages.map((m) => m.id)).toEqual([20, 21]);
  await act(async () => {
    slowA(ok([{ id: 2, location_id: 7 }]));
  });
  expect(result.current.messages.map((m) => m.id)).toEqual([20, 21]);
});
