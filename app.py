from flask import Flask, render_template, request, session, redirect, url_for, send_from_directory
from flask_socketio import SocketIO, emit, join_room, leave_room
import os
from datetime import datetime
import secrets
import base64
import json
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from PIL import Image
import io

# Инициализация приложения
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', secrets.token_hex(16))
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024  OC# Ограничение загрузки файлов 5MB

# Инициализация SocketIO
socketio = SocketIO(app, cors_allowed_origins="*")

# Папка для загрузки файлов
UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# В реальном проекте нужно использовать БД, но для примера храним в памяти.
chat_rooms = {}
active_users = {}

# Функция для генерации ключа шифрования из пароля
def generate_key(password: str, salt: bytes = None) -> tuple:
    if salt is None:
        salt = os.urandom(16)
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(password.encode()))
    return key, salt

# Главная страница - создание новой комнаты
@app.route('/')
def index():
    return render_template('index.html')

# Страница чат-комнаты
@app.route('/chat/<room_id>')
def chat_room(room_id):
    return render_template('chat.html', room_id=room_id)

# Serve uploaded files
@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

# Обработчик события подключения нового клиента
@socketio.on('connect')
def handle_connect():
    print(f'Клиент подключился: {request.sid}')

# Обработчик события отключения клиента
@socketio.on('disconnect')
def handle_disconnect():
    user_session_id = request.sid
    if user_session_id in active_users:
        username, room_id = active_users[user_session_id]
        del active_users[user_session_id]
        # Уведомляем комнату, что пользователь вышел
        emit('user_left', {
            'username': username, 
            'msg': f'{username} покинул(а) чат.',
            'timestamp': datetime.now().strftime('%H:%M:%S')
        }, to=room_id)
        print(f'Пользователь {username} отключился')

# Обработчик события входа пользователя в комнату
@socketio.on('join')
def handle_join(data):
    username = data['username']
    room_id = data['room_id']
    password = data['password']  # Пароль для шифрования
    
    # Генерируем ключ шифрования
    key, salt = generate_key(password)
    fernet = Fernet(key)
    
    # Сохраняем данные пользователя
    active_users[request.sid] = (username, room_id)
    # Присоединяем сокет к комнате
    join_room(room_id)
    
    # Инициализируем комнату если её нет
    if room_id not in chat_rooms:
        chat_rooms[room_id] = {
            'messages': [],
            'users': [],
            'salt': salt.hex()  # Сохраняем salt для генерации ключа
        }
    
    # Добавляем пользователя в комнату
    if username not in chat_rooms[room_id]['users']:
        chat_rooms[room_id]['users'].append(username)
    
    # Отправляем историю сообщений новому пользователю
    encrypted_messages = chat_rooms[room_id]['messages']
    emit('load_messages', encrypted_messages)
    
    # Уведомляем комнату о новом пользователе
    join_message = {
        'type': 'system',
        'username': 'Система',
        'message': f'{username} присоединился(ась) к чату.',
        'timestamp': datetime.now().strftime('%H:%M:%S')
    }
    encrypted_join_message = fernet.encrypt(json.dumps(join_message).encode())
    
    # Сохраняем сообщение в истории
    chat_rooms[room_id]['messages'].append({
        'encrypted_data': encrypted_join_message.decode(),
        'iv': None  # Для совместимости с фронтендом
    })
    
    # Отправляем сообщение всем в комнате
    emit('new_message', {
        'encrypted_data': encrypted_join_message.decode(),
        'iv': None
    }, to=room_id)
    
    print(f'Пользователь {username} присоединился к комнате {room_id}')

# Обработчик нового сообщения
@socketio.on('send_message')
def handle_message(data):
    user_session_id = request.sid
    if user_session_id not in active_users:
        return
    
    username, room_id = active_users[user_session_id]
    encrypted_data = data['encrypted_data']
    iv = data['iv']
    
    # Просто пересылаем сообщение всем в комнате
    # Расшифровка будет на клиенте
    message_packet = {
        'encrypted_data': encrypted_data,
        'iv': iv
    }
    
    # Сохраняем в истории
    chat_rooms[room_id]['messages'].append(message_packet)
    
    # Отправляем всем в комнате
    emit('new_message', message_packet, to=room_id)

# Обработчик загрузки файла
@socketio.on('upload_file')
def handle_file_upload(data):
    user_session_id = request.sid
    if user_session_id not in active_users:
        return
    
    username, room_id = active_users[user_session_id]
    file_data = data['file_data']
    file_name = data['file_name']
    file_type = data['file_type']
    encrypted_data = data['encrypted_data']
    iv = data['iv']
    
    # Сохраняем файл
    file_id = secrets.token_hex(8)
    file_extension = os.path.splitext(file_name)[1]
    saved_file_name = f"{file_id}{file_extension}"
    file_path = os.path.join(app.config['UPLOAD_FOLDER'], saved_file_name)
    
    # Декодируем и сохраняем файл
    with open(file_path, 'wb') as f:
        f.write(base64.b64decode(file_data))
    
    # Создаем сообщение о файле
    file_message = {
        'type': 'file',
        'file_id': file_id,
        'file_name': file_name,
        'file_type': file_type,
        'encrypted_data': encrypted_data,
        'iv': iv
    }
    
    # Сохраняем в истории и отправляем
    chat_rooms[room_id]['messages'].append(file_message)
    emit('new_message', file_message, to=room_id)

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    socketio.run(app, debug=True, host='0.0.0.0', port=port)
