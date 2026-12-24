// The same moves through chat_relay/protocol.js's Room as tests/test_drawing_chat.py makes through
// systems/drawing_chat.py's: reads {"id", "lines", "rank", "members", "moves"} on stdin and prints what the room sent
// for each.
import { Room } from "../chat_relay/protocol.js";

let text = "";
for await (const chunk of process.stdin) text += chunk;
const { id, lines, rank, members, moves } = JSON.parse(text);
const room = new Room(id, lines, rank);
const sent = moves.map((move) => {
  if (move.replay) return room.replay();
  if (move.join) return room.join({ ...members[move.join] });   // each its own, as each connection's is
  if (move.leave) return room.leave(members[move.leave]);
  return room.handle(members[move.who], move.do, move.now);
});
process.stdout.write(JSON.stringify({ sent, points: room.points, lines: room.lines.length, name: room.name,
  people: room.members.map((m) => m.id) }));
