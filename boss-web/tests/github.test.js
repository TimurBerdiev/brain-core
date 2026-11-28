import assert from 'node:assert/strict';
import { test } from 'node:test';
import { GitHub } from '../github.js';
import { issueModel, newTask, statusChange } from '../model.js';

const rawIssue = { number: 42, title: 'Plan the launch', body: 'Waiting on: A decision\n\nCurrent details.',
  labels: [{ name: 'input-needed' }, { name: 'ws:ops' }], state: 'open', updated_at: '2026-11-25T10:00:00Z',
  html_url: 'https://github.com/owner/brain/issues/42' };
const yamlFile = text => ({ content: Buffer.from(text).toString('base64') });

test('new tasks validate input before writing and use the worker task format', () => {
  for (const priority of ['p1', 'p2', 'p3']) {
    const task = newTask({ title: '  Ship Boss  ', description: 'A real goal', priority }, 'owner');
    assert.equal(task.title, 'Ship Boss');
    assert.deepEqual(task.labels, ['ready', priority]);
    assert.deepEqual(task.assignees, ['owner']);
    assert.match(task.body, /^## Goal\n\nA real goal\n\n## Done when\n\n## Plan\n\n## Next\n$/);
  }
  for (const input of [{ title: ' ' }, { title: 'x'.repeat(257) }, { title: 'Task', priority: 'p4' }]) {
    assert.throws(() => newTask(input, 'owner'));
  }
  assert.throws(() => newTask({ title: 'Task' }, ''), /task owner/);
});

test('description lines resembling task metadata survive moves and answers', () => {
  const data = newTask({ title: 'Task', description: 'Waiting on: a delivery\nCheck after: next week' }, 'owner');
  const issue = issueModel({ number: 1, ...data });
  assert.equal(issue.waitingOn, '');
  const held = statusChange(issue, 'on-hold', 'Approval', '2026-12-01');
  const resumed = statusChange(issueModel({ ...issue, ...held }), 'ready');
  assert.equal(resumed.body, data.body);
  assert.match(resumed.body, /> Waiting on: a delivery\n> Check after: next week/);
});

test('create discovers connected task repos, ensures labels, and assigns a real issue to the owner', async t => {
  const writes = [];
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    const path = url.pathname;
    const body = options.body && JSON.parse(options.body);
    if (options.method === 'POST') writes.push([path, body]);
    switch (path) {
      case '/repos/owner/brain/contents/repos.yaml':
        return Response.json(yamlFile('repos: { site: { remote: "https://github.com/owner/web", tasks: assigned } }'));
      case '/repos/owner/brain/contents/workspace.yaml': return Response.json(yamlFile('github: owner'));
      case '/repos/owner/web/labels/ready': return Response.json({ name: 'ready' });
      case '/repos/owner/web/labels/p1': return Response.json({ message: 'Not Found' }, { status: 404 });
      case '/repos/owner/web/labels': return Response.json(body, { status: 201 });
      case '/repos/owner/web/issues': return Response.json({ ...rawIssue, ...body,
        labels: body.labels.map(name => ({ name })), assignees: body.assignees.map(login => ({ login })) }, { status: 201 });
      default: assert.fail(`Unexpected request: ${path}`);
    }
  });
  const client = new GitHub('owner/brain', 'sample-token');
  assert.deepEqual(await client.createTargets(), [{ repo: '', name: 'owner/brain' }, { repo: 'owner/web', name: 'site · owner/web' }]);
  await assert.rejects(client.create({ title: 'Task', repo: 'stranger/repo' }), /connected task repository/);
  await assert.rejects(client.create({ title: ' ', repo: 'owner/web' }), /title/);
  assert.equal(writes.length, 0);
  const issue = await client.create({ title: 'Ship Boss', description: 'From my phone', priority: 'p1', repo: 'owner/web' });
  assert.equal(issue.repoAlias, 'site');
  assert.equal(issue.ref, 'site#42');
  assert.equal(issue.status, 'ready');
  assert.equal(issue.priorityLabel, 'p1');
  assert.deepEqual(issue.assignees, ['owner']);
  assert.deepEqual(writes.map(([path]) => path), ['/repos/owner/web/labels', '/repos/owner/web/issues']);
});

test('create reports permission errors without creating an unlabelled issue', async t => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({ message: 'Forbidden' }, { status: 403 }));
  const client = new GitHub('owner/brain', 'sample-token');
  client.registryLoaded = true;
  client.owner = 'owner';
  await assert.rejects(client.create({ title: 'Task' }), /GitHub 403/);
});

test('an accepted issue missing assignment or labels is returned as a known-created warning', async t => {
  let posts = 0;
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (options.method !== 'POST') return Response.json({ name: url.pathname.split('/').at(-1) });
    posts++;
    return Response.json({ ...rawIssue, title: 'Task', assignees: [], labels: [] }, { status: 201 });
  });
  const client = new GitHub('owner/brain', 'sample-token');
  client.registryLoaded = true;
  client.owner = 'owner';
  await assert.rejects(client.create({ title: 'Task' }), error => {
    assert.equal(error.createdIssue.number, 42);
    assert.match(error.message, /Created #42.*ready, p2, assignee @owner/);
    assert.match(error.message, /Do not create it again/);
    return true;
  });
  assert.equal(posts, 1);
});

test('workspace discovery, issue paging, fresh card reply and authenticated image transport', async t => {
  const requests = [];
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url.origin, 'https://api.github.com');
    assert.equal(options.headers.Authorization, 'Bearer sample-token');
    assert.equal(options.credentials, 'omit');
    assert.equal(options.cache, 'no-store');
    requests.push([options.method, url.pathname, options.body && JSON.parse(options.body)]);
    const path = url.pathname.replace(/^\/repos\/owner\//, '');
    const page = url.searchParams.get('page');
    switch (path) {
      case 'brain/branches': return Response.json([]);
      case 'brain/contents/repos.yaml': return Response.json(yamlFile('repos:\n  site: { remote: "git@github.com:owner/web.git", tasks: assigned }'));
      case 'brain/contents/workspace.yaml': return Response.json(yamlFile('github: "owner" # profile'));
      case 'brain/issues':
        if (!page) return Response.json([rawIssue]);
        if (page === '1') return Response.json(Array.from({ length: 100 }, () => ({ pull_request: {} })));
        return Response.json([rawIssue]);
      case 'web/issues': return Response.json([{ ...rawIssue, number: 38 }]);
      case 'brain/issues/42/events': return Response.json([]);
      case 'web/issues/38/events': return Response.json([
        { event: 'labeled', label: { name: 'in-review' }, created_at: '2026-11-01T10:00:00Z' },
        { event: 'labeled', label: { name: 'input-needed' }, created_at: '2026-11-11T10:00:00Z' },
        { event: 'labeled', label: { name: 'p1' }, created_at: '2026-11-25T10:00:00Z' },
      ]);
      case 'web/issues/38/comments':
        return Response.json(options.method === 'GET' ? [{ body: '<!-- card -->\n### Launch?', user: { login: 'agent' } }] : {});
      case 'web/issues/38': return Response.json(options.method === 'GET' ? { ...rawIssue, number: 38 }
        : { ...rawIssue, number: 38, body: 'Current details.', labels: [{ name: 'ready' }] });
      case 'web/contents/38/evidence.png':
        assert.equal(url.searchParams.get('ref'), 'cards');
        assert.equal(options.headers.Accept, 'application/vnd.github.raw+json');
        return new Response('image data', { headers: { 'Content-Type': 'image/png' } });
      default: assert.fail(`Unexpected request: ${path}`);
    }
  });
  const client = new GitHub('owner/brain', 'sample-token');
  await client.check();
  const queue = await client.list('queue');
  assert.equal(queue.owner, 'owner');
  assert.deepEqual(queue.warnings, []);
  assert.deepEqual(queue.issues.map(i => i.ref), ['#42', 'site#38']);
  assert.equal(queue.issues[1].waitingSince, '2026-11-11T10:00:00Z');
  const { issue, comments } = await client.detail(queue.issues[1]);
  assert.equal(comments[0].author, 'agent');
  assert.equal((await client.reply(issue, '<!-- answer -->')).status, 'ready');
  assert.deepEqual(requests.slice(-3), [
    ['GET', '/repos/owner/web/issues/38', undefined],
    ['POST', '/repos/owner/web/issues/38/comments', { body: '<!-- answer -->' }],
    ['PATCH', '/repos/owner/web/issues/38', { body: 'Current details.', labels: ['ready', 'ws:ops'] }],
  ]);
  const url = await client.image('https://github.com/owner/web/raw/cards/38/evidence.png');
  assert.match(url, /^blob:/);
  URL.revokeObjectURL(url);
  assert.equal(await client.image('https://example.org/evidence.png'), 'https://example.org/evidence.png');
});

test('search and completed discover task repos on a fresh connection without a queue refresh', async t => {
  let registryReads = 0;
  t.mock.method(globalThis, 'fetch', async (url, { headers }) => {
    assert.equal(headers.Authorization, 'Bearer replacement-token');
    switch (url.pathname) {
      case '/repos/owner/brain/contents/repos.yaml':
        registryReads++;
        return Response.json(yamlFile('repos: { site: { remote: "https://github.com/owner/web", tasks: true } }'));
      case '/repos/owner/brain/contents/workspace.yaml': return Response.json(yamlFile('github: owner'));
      case '/repos/owner/brain/issues': return Response.json([]);
      case '/repos/owner/web/issues': return Response.json([{ ...rawIssue, state: 'closed', state_reason: 'completed' }]);
      default: assert.fail(`Unexpected request: ${url.pathname}`);
    }
  });
  const client = new GitHub('owner/brain', 'replacement-token');
  const [search, completed] = await Promise.all([client.list('search'), client.list('completed')]);
  assert.equal(registryReads, 1);
  assert.deepEqual(search.issues.map(issue => issue.ref), ['site#42']);
  assert.deepEqual(completed.issues.map(issue => issue.ref), ['site#42']);
});

test('a standalone task repo uses the signed-in account when Brain files are absent', async t => {
  t.mock.method(globalThis, 'fetch', async url => {
    switch (url.pathname) {
      case '/repos/team/boss/contents/repos.yaml':
      case '/repos/team/boss/contents/workspace.yaml':
        return Response.json({ message: 'Not Found' }, { status: 404 });
      case '/user': return Response.json({ login: 'Roman' });
      case '/repos/team/boss/issues':
        return Response.json([{ ...rawIssue, assignees: [{ login: 'Timur' }] }]);
      default: assert.fail(`Unexpected request: ${url.pathname}`);
    }
  });
  const queue = await new GitHub('team/boss', 'sample-token').list('queue');
  assert.equal(queue.owner, 'Roman');
  assert.deepEqual(queue.warnings, []);
  assert.deepEqual(queue.issues[0].assignees, ['Timur']);
});
