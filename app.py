from flask import Flask, render_template, request, jsonify
from flask_socketio import SocketIO, join_room, leave_room, emit
import random
import string
from datetime import datetime

app = Flask(__name__)
app.config['SECRET_KEY'] = 'replace-with-a-secret'
socketio = SocketIO(app, cors_allowed_origins="*")  # CORS allow for simplicity

# In-memory storage: rooms -> dict with metadata
rooms = {} 
# each room: {
#   "code": "1234",
#   "participants": { sid: {"name": name, "joined_at": iso, "pressed": None (iso)} },
#   "order": [ (name, pressed_iso) ... ],
#   "started": False
# }

def make_room_code():
    # generate unique 4-digit numeric code
    while True:
        code = "{:04d}".format(random.randint(0, 9999))
        if code not in rooms:
            return code

@app.route('/')
def user_page():
    return render_template('user.html')

@app.route('/admin')
def admin_page():
    # admin UI: show existing rooms and controls
    return render_template('admin.html')

@app.route('/create-room', methods=['POST'])
def create_room():
    code = make_room_code()
    rooms[code] = {
        "code": code,
        "participants": {},  # keyed by sid
        "started": False
    }
    return jsonify({"room": code})

@app.route('/list-rooms', methods=['GET'])
def list_rooms():
    return jsonify({"rooms": list(rooms.keys())})

# SOCKET.IO EVENTS

@socketio.on('join_room')
def on_join_room(data):
    """
    data: { "name": <str>, "room": <code> }
    """
    name = data.get('name', '').strip()
    room = data.get('room', '').strip()
    sid = request.sid

    if room not in rooms:
        emit('join_error', {"error": "ไม่มีเลขห้องนี้"})
        return

    # associate participant
    rooms[room]["participants"][sid] = {
        "name": name or "Anonymous",
        "joined_at": datetime.utcnow().isoformat(),
        "pressed": None
    }
    join_room(room)
    # notify the joining client of current game state
    emit('joined_success', {"room": room, "started": rooms[room]["started"]})
    # broadcast to admin / room about new participant list
    broadcast_participants(room)

@socketio.on('leave_room')
def on_leave_room(data):
    room = data.get('room')
    sid = request.sid
    if room and room in rooms and sid in rooms[room]["participants"]:
        del rooms[room]["participants"][sid]
        leave_room(room)
        broadcast_participants(room)

@socketio.on('start_game')
def on_start_game(data):
    """
    Admin triggers game start for a room
    data: {"room": code}
    """
    room = data.get('room')
    if not room or room not in rooms:
        emit('admin_error', {"error": "room not found"})
        return
    rooms[room]["started"] = True
    # reset previous presses
    for p in rooms[room]["participants"].values():
        p["pressed"] = None
    # notify all users in that room
    emit('game_started', {"room": room}, room=room)
    broadcast_participants(room)

@socketio.on('reset_game')
def on_reset_game(data):
    room = data.get('room')
    if room in rooms:
        rooms[room]["started"] = False
        for p in rooms[room]["participants"].values():
            p["pressed"] = None
        emit('game_reset', {"room": room}, room=room)
        broadcast_participants(room)

@socketio.on('press_button')
def on_press_button(data):
    """
    When a user presses Go.
    data: {"room": code}
    """
    sid = request.sid
    room = data.get('room')
    if not room or room not in rooms:
        emit('press_error', {"error": "room not found"})
        return
    if sid not in rooms[room]["participants"]:
        emit('press_error', {"error": "not in room"})
        return
    if not rooms[room]["started"]:
        emit('press_error', {"error": "game not started"})
        return
    now = datetime.utcnow().isoformat()
    rooms[room]["participants"][sid]["pressed"] = now
    # recompute order (sorted by press time ascending, None goes last)
    ordered = sorted(rooms[room]["participants"].values(), key=lambda x: x["pressed"] or "9999")
    # create display list
    leaderboard = [{"name": p["name"], "pressed": p["pressed"]} for p in ordered]
    # broadcast updated leaderboard to admin and room
    emit('leaderboard', {"leaderboard": leaderboard}, room=room)
    broadcast_participants(room)

@socketio.on('admin_press')
def on_admin_press(data):
    """
    Admin-side manual press for a participant (simulate pressing for testing).
    data: {"room": code, "name": name}
    """
    room = data.get('room')
    name = data.get('name')
    if not room or room not in rooms:
        emit('admin_error', {"error": "room not found"})
        return
    # find participant sid by name
    target_sid = None
    for sid, p in rooms[room]["participants"].items():
        if p["name"] == name:
            target_sid = sid
            break
    if not target_sid:
        emit('admin_error', {"error": "participant not found"})
        return
    now = datetime.utcnow().isoformat()
    rooms[room]["participants"][target_sid]["pressed"] = now
    ordered = sorted(rooms[room]["participants"].values(), key=lambda x: x["pressed"] or "9999")
    leaderboard = [{"name": p["name"], "pressed": p["pressed"]} for p in ordered]
    emit('leaderboard', {"leaderboard": leaderboard}, room=room)
    broadcast_participants(room)

def broadcast_participants(room):
    # Build participants list for admin display (name, pressed)
    parts = []
    for p in rooms[room]["participants"].values():
        parts.append({"name": p["name"], "joined_at": p["joined_at"], "pressed": p["pressed"]})
    emit('participants', {"participants": parts, "started": rooms[room]["started"], "room": room}, room=room)

@socketio.on('disconnect')
def on_disconnect():
    sid = request.sid
    # remove from any room
    removed_rooms = []
    for room, info in list(rooms.items()):
        if sid in info["participants"]:
            del info["participants"][sid]
            removed_rooms.append(room)
            broadcast_participants(room)
    # optionally clean empty rooms (we keep rooms until admin removes or server restart)
    # (no automatic removal to avoid surprises)

if __name__ == '__main__':
    # local run
    socketio.run(app, host='0.0.0.0', port=5000)
