import telebot
from telebot import types
from supabase import create_client, Client
import uuid
import os
import math
import threading
import time
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv('BOT_TOKEN')
SUPABASE_URL = os.getenv('SUPABASE_URL')
SUPABASE_KEY = os.getenv('SUPABASE_KEY')
MASTER_TG_ID = 329435071

bot = telebot.TeleBot(BOT_TOKEN)
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

temp_avatars = {}
temp_master_data = {}
temp_assign_lists = {}

# --- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ---
def get_mention(name, tg_id):
    if not tg_id: return name
    return f"<a href='tg://user?id={tg_id}'>{name}</a>"

def get_status_ru(status):
    return {'alive': 'жив', 'wounded': 'ранен', 'dead': 'мертв'}.get(status, status)

def is_attacks_enabled():
    res = supabase.table('quest_settings').select('value').eq('key', 'attacks_enabled').execute()
    return res.data[0]['value'] == 'true' if res.data else True

def get_or_create_player(tg_user):
    tg_id = tg_user.id
    name = tg_user.first_name
    res = supabase.table('users').select('*').eq('telegram_id', tg_id).execute()
    if not res.data:
        new_id = str(uuid.uuid4())
        supabase.table('users').insert({'id': new_id, 'name': name, 'telegram_id': tg_id}).execute()
        user_id = new_id
    else:
        user_id = res.data[0]['id']
    
    q_res = supabase.table('quest_players').select('*').eq('user_id', user_id).execute()
    if not q_res.data:
        supabase.table('quest_players').insert({'user_id': user_id, 'hp': 10, 'max_hp': 10, 'defense': 2, 'strength': 2}).execute()
        q_res = supabase.table('quest_players').select('*').eq('user_id', user_id).execute()
    return user_id, q_res.data[0]

def get_player_factions(user_id):
    res = supabase.table('quest_alliance_members').select('quest_alliances(name)').eq('user_id', user_id).eq('status', 'accepted').execute()
    if not res.data: return "Нейтрал"
    return ", ".join([f['quest_alliances']['name'] for f in res.data])

def get_player_inventory(user_id):
    res = supabase.table('quest_inventory').select('*, quest_items(name)').eq('user_id', user_id).execute()
    if not res.data: return "Пусто"
    return ", ".join([item['quest_items']['name'] for item in res.data])

def get_main_keyboard(tg_id):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(types.KeyboardButton('⚔️ Напасть'), types.KeyboardButton('🌍 Мир'))
    markup.add(types.KeyboardButton('🎒 Инвентарь'), types.KeyboardButton('📜 Миссии'))
    markup.add(types.KeyboardButton('🛡 Фракции'), types.KeyboardButton('💸 Перевести деньги'))
    if tg_id == MASTER_TG_ID:
        markup.add(types.KeyboardButton('👑 Мастер'))
    return markup

def log_event(text):
    res = supabase.table('quest_settings').select('value').eq('key', 'log_chat_id').execute()
    if res.data and res.data[0]['value']:
        try: bot.send_message(res.data[0]['value'], text, parse_mode='Markdown')
        except: pass

def get_player_stats(user_id):
    p = supabase.table('quest_players').select('strength').eq('user_id', user_id).execute().data[0]
    inv = supabase.table('quest_inventory').select('*, quest_items(*)').eq('user_id', user_id).eq('is_equipped', True).execute()
    total_str = p['strength']
    total_pierce = 0
    for item in inv.data:
        total_str += item['quest_items']['attack_bonus']
        total_pierce += item['quest_items'].get('armor_pierce', 0)
    return total_str, total_pierce

def format_money(amount):
    return f"{amount} z₮"

# --- ПРОФИЛИ И МИР ---
@bot.message_handler(commands=['start'])
def start(message):
    get_or_create_player(message.from_user)
    bot.send_message(message.chat.id, f"Добро пожаловать в квест, {message.from_user.first_name}!", reply_markup=get_main_keyboard(message.from_user.id))

@bot.message_handler(func=lambda message: message.text == '🌍 Мир')
def world_menu(message):
    user_id, _ = get_or_create_player(message.from_user)
    players = supabase.table('quest_players').select('user_id, hp, users(name)').execute()
    
    markup = types.InlineKeyboardMarkup()
    for p in players.data:
        status_icon = '🩸' if p['hp'] <= 0 else ('🟡' if p['hp'] < 5 else '🟢')
        is_me = (p['user_id'] == user_id)
        me_tag = " (Вы)" if is_me else ""
        markup.add(types.InlineKeyboardButton(f"{status_icon} {p['users']['name']}{me_tag}", callback_data=f"view_{p['user_id']}"))
    bot.send_message(message.chat.id, "🌍 *Жители мира:*", parse_mode='Markdown', reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('view_'))
def view_profile(call):
    bot.answer_callback_query(call.id)
    target_id = call.data.split('_')[1]
    current_id, _ = get_or_create_player(call.from_user)
    
    player = supabase.table('quest_players').select('*, users(name)').eq('user_id', target_id).execute().data[0]
    name = player['users']['name']
    factions = get_player_factions(target_id)
    inventory = get_player_inventory(target_id)
    att_bonus, pierce = get_player_stats(target_id)
    
    status_emoji = '🩸' if player['hp'] <= 0 else ('🟡' if player['hp'] < 5 else '🟢')
    status_text = get_status_ru(player['status'])
    
    money_text = f"\n💰 Талеры: {format_money(player['star_thalers'])}" if target_id == current_id else ""
    
    text = (f"👤 *{name}*\nФракции: {factions}\nСтатус: {status_emoji} {status_text}\n"
            f"❤️ HP: {player['hp']}/{player['max_hp']}\n🛡 Броня: {player['defense']}\n"
            f"⚔️ Сила: {att_bonus} (Пробой брони: {pierce}){money_text}\n"
            f"🎒 Инвентарь: {inventory}\n\n"
            f"📜 История: {player['history'] or 'Скрыто'}")
            
    if player.get('avatar_id'):
        try: bot.send_photo(call.message.chat.id, player['avatar_id'], caption=text, parse_mode='Markdown')
        except: bot.send_message(call.message.chat.id, text, parse_mode='Markdown')
    else:
        bot.send_message(call.message.chat.id, text, parse_mode='Markdown')

# --- ДЕНЬГИ ---
@bot.message_handler(func=lambda message: message.text == '💸 Перевести деньги')
def pay_menu(message):
    user_id, _ = get_or_create_player(message.from_user)
    players = supabase.table('quest_players').select('user_id, users(name)').neq('user_id', user_id).execute()
    markup = types.InlineKeyboardMarkup()
    for p in players.data:
        markup.add(types.InlineKeyboardButton(f"Кому: {p['users']['name']}", callback_data=f"payto_{p['user_id']}"))
    bot.send_message(message.chat.id, "Кому перевести талеры?", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('payto_'))
def pay_amount(call):
    bot.answer_callback_query(call.id)
    target_id = call.data.split('_')[1]
    temp_master_data[f"pay_{call.from_user.id}"] = target_id
    msg = bot.send_message(call.message.chat.id, "Введи сумму для перевода (в z₮):")
    bot.register_next_step_handler(msg, pay_execute)

def pay_execute(message):
    try:
        amount = int(message.text)
        if amount <= 0: return bot.send_message(message.chat.id, "Сумма должна быть больше 0.")
        
        sender_id, sender = get_or_create_player(message.from_user)
        target_id = temp_master_data.get(f"pay_{message.from_user.id}")
        if not target_id: return bot.send_message(message.chat.id, "Ошибка перевода.")
        
        target = supabase.table('quest_players').select('*').eq('user_id', target_id).execute().data[0]
        
        if sender['star_thalers'] < amount:
            return bot.send_message(message.chat.id, "У тебя недостаточно талеров.")
            
        supabase.table('quest_players').update({'star_thalers': sender['star_thalers'] - amount}).eq('user_id', sender_id).execute()
        supabase.table('quest_players').update({'star_thalers': target['star_thalers'] + amount}).eq('user_id', target_id).execute()
        
        bot.send_message(message.chat.id, f"Успешно переведено {format_money(amount)}!", reply_markup=get_main_keyboard(message.from_user.id))
    except ValueError:
        bot.send_message(message.chat.id, "Введи число!", reply_markup=get_main_keyboard(message.from_user.id))

# --- НАПАДЕНИЯ ---
@bot.message_handler(func=lambda message: message.text == '⚔️ Напасть')
def attack_menu(message):
    if not is_attacks_enabled():
        return bot.send_message(message.chat.id, "🕊 Сейчас действует перемирие. Атаки запрещены Мастером.")
        
    user_id, player = get_or_create_player(message.from_user)
    if player['hp'] <= 0: return bot.send_message(message.chat.id, "Ты ранен и не можешь нападать.")
    
    if player.get('last_attack_time'):
        try:
            last_atk = datetime.fromisoformat(player['last_attack_time'].replace('Z', '+00:00'))
            now = datetime.now(timezone.utc)
            diff = timedelta(minutes=15) - (now - last_atk)
            if diff.total_seconds() > 0:
                mins = int(diff.total_seconds() // 60) + 1
                return bot.send_message(message.chat.id, f"⏳ Ты слишком устал. Подожди 15 минут перед следующей атакой, осталось {mins} минут.")
        except: pass

    targets = supabase.table('quest_players').select('user_id, users(name)').neq('user_id', user_id).gt('hp', 0).execute()
    markup = types.InlineKeyboardMarkup()
    for p in targets.data: markup.add(types.InlineKeyboardButton(f"⚔️ {p['users']['name']}", callback_data=f"atk_{p['user_id']}"))
    if targets.data: bot.send_message(message.chat.id, "Выбери цель:", reply_markup=markup)
    else: bot.send_message(message.chat.id, "Нет доступных целей (все либо ранены, либо это ты).")

@bot.callback_query_handler(func=lambda call: call.data.startswith('atk_'))
def perform_attack(call):
    bot.answer_callback_query(call.id)
    if not is_attacks_enabled():
        return bot.send_message(call.message.chat.id, "🕊 Сейчас действует перемирие. Атаки запрещены Мастером.")

    attacker_id, attacker = get_or_create_player(call.from_user)
    defender_id = call.data.split('_')[1]
    
    defender = supabase.table('quest_players').select('*, users(name)').eq('user_id', defender_id).execute().data[0]
    if defender['hp'] <= 0:
        return bot.send_message(call.message.chat.id, "🩸 Он уже без сознания. Добивать раненых — дело Мастера.")

    atk_str, atk_pierce = get_player_stats(attacker_id)
    effective_armor = max(0, defender['defense'] - atk_pierce)
    damage = max(0, atk_str - effective_armor) 
    
    if damage == 0:
        supabase.table('quest_players').update({'last_attack_time': datetime.now(timezone.utc).isoformat()}).eq('user_id', attacker_id).execute()
        return bot.send_message(call.message.chat.id, f"🛡 Твой удар не пробил броню {defender['users']['name']}! Урона нет.")

    new_hp = max(0, defender['hp'] - damage)
    new_status = 'wounded' if new_hp <= 0 else 'alive'
    
    supabase.table('quest_players').update({'hp': new_hp, 'status': new_status, 'last_attack_time': datetime.now(timezone.utc).isoformat()}).eq('user_id', attacker_id).execute()
    supabase.table('quest_players').update({'hp': new_hp, 'status': new_status}).eq('user_id', defender_id).execute()
    supabase.table('quest_attacks').insert({'attacker_id': attacker_id, 'defender_id': defender_id, 'damage': damage}).execute()
    
    bot.send_message(call.message.chat.id, f"Ты напал на {defender['users']['name']}!\nПробито брони: {atk_pierce}\nУрон: {damage}\nОстаток HP: {new_hp}.")
    log_event(f"💥 *Вспышка ярости!* *{call.from_user.first_name}* наносит удар по *{defender['users']['name']}*! Урон: {damage}. Осталось HP: {new_hp}.")

# --- МИССИИ (ИГРОК) ---
@bot.message_handler(func=lambda message: message.text == '📜 Миссии')
def missions_menu(message):
    user_id, _ = get_or_create_player(message.from_user)
    res = supabase.table('quest_missions').select('*').eq('user_id', user_id).in_('status', ['active', 'review']).execute()
    
    if not res.data:
        return bot.send_message(message.chat.id, "У тебя нет активных миссий.")
        
    text = "📜 *Твои миссии:*\n\n"
    markup = types.InlineKeyboardMarkup()
    for m in res.data:
        status_icon = "🕒 (На проверке)" if m['status'] == 'review' else ""
        text += f"▪️ {m['text']} {status_icon}\n\n"
        if m['status'] == 'active':
            markup.add(types.InlineKeyboardButton(f"Сдать: {m['text'][:20]}...", callback_data=f"submit_m_{m['id']}"))
            
    bot.send_message(message.chat.id, text, parse_mode='Markdown', reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('submit_m_'))
def submit_mission(call):
    bot.answer_callback_query(call.id)
    mission_id = call.data.split('_')[2]
    supabase.table('quest_missions').update({'status': 'review'}).eq('id', mission_id).execute()
    
    user_id, _ = get_or_create_player(call.from_user)
    mission = supabase.table('quest_missions').select('*').eq('id', mission_id).execute().data[0]
    
    try: 
        bot.send_message(MASTER_TG_ID, f"📜 Игрок {call.from_user.first_name} сдал миссию:\n{mission['text']}\n\nЗайди в 👑 Мастер -> ⚖️ Управление миссиями.")
    except Exception as e:
        print(f"Ошибка отправки Мастеру: {e}")
    
    bot.edit_message_text("Миссия отправлена Мастеру на проверку.", call.message.chat.id, call.message.message_id)

# --- ФРАКЦИИ ---
@bot.message_handler(func=lambda message: message.text == '🛡 Фракции')
def faction_menu(message):
    user_id, _ = get_or_create_player(message.from_user)
    res = supabase.table('quest_alliance_members').select('*, quest_alliances(id, name, leader_id)').eq('user_id', user_id).eq('status', 'accepted').execute()
    markup = types.InlineKeyboardMarkup()
    text = "🛡 *Твои фракции:*\n\n"
    seen_ids = set()
    if res.data:
        for item in res.data:
            alliance = item['quest_alliances']
            if alliance['id'] in seen_ids: continue
            seen_ids.add(alliance['id'])
            is_leader = (alliance['leader_id'] == user_id)
            text += f"🏰 *{alliance['name']}* {'(Лидер)' if is_leader else ''}\n"
            markup.add(types.InlineKeyboardButton(f"⚔️ Атака: {alliance['name']}", callback_data=f"fac_atk_{alliance['id']}"))
            if is_leader:
                markup.add(types.InlineKeyboardButton(f"⚙️ Управление: {alliance['name']}", callback_data=f"fac_manage_{alliance['id']}"))
            markup.add(types.InlineKeyboardButton(f"🚪 Выйти из {alliance['name']}", callback_data=f"fac_leave_{alliance['id']}"))
    else:
        text = "Ты пока не состоишь во фракциях."
        
    markup.add(types.InlineKeyboardButton("➕ Создать фракцию", callback_data="create_faction"))
    invites = supabase.table('quest_alliance_members').select('*, quest_alliances(id, name)').eq('user_id', user_id).eq('status', 'pending').execute()
    if invites.data:
        text += "\n\n📩 *Приглашения:*"
        for inv in invites.data:
            markup.add(types.InlineKeyboardButton(f"✅ Принять: {inv['quest_alliances']['name']}", callback_data=f"join_fac_{inv['alliance_id']}"))
            markup.add(types.InlineKeyboardButton(f"❌ Отклонить: {inv['quest_alliances']['name']}", callback_data=f"decline_fac_{inv['alliance_id']}"))
    bot.send_message(message.chat.id, text, parse_mode='Markdown', reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == 'create_faction')
def create_faction(call):
    bot.answer_callback_query(call.id)
    bot.send_message(call.message.chat.id, "Введи название фракции:")
    bot.register_next_step_handler(call.message, save_faction)

def save_faction(message):
    forbidden = ['👤 Профиль', '⚔️ Напасть', '🎒 Инвентарь', '📜 Миссии', '🛡 Фракции', '🌍 Мир', '💸 Перевести деньги', '👑 Мастер']
    if message.text in forbidden:
        return bot.send_message(message.chat.id, "Создание отменено.", reply_markup=get_main_keyboard(message.from_user.id))
    user_id, _ = get_or_create_player(message.from_user)
    a_res = supabase.table('quest_alliances').insert({'name': message.text, 'leader_id': user_id}).execute()
    supabase.table('quest_alliance_members').insert({'alliance_id': a_res.data[0]['id'], 'user_id': user_id, 'status': 'accepted'}).execute()
    bot.send_message(message.chat.id, f"Фракция *{message.text}* создана!", parse_mode='Markdown', reply_markup=get_main_keyboard(message.from_user.id))

@bot.callback_query_handler(func=lambda call: call.data.startswith('fac_leave_'))
def leave_faction(call):
    bot.answer_callback_query(call.id)
    faction_id = call.data.split('_')[2]
    user_id, _ = get_or_create_player(call.from_user)
    supabase.table('quest_alliance_members').delete().eq('alliance_id', faction_id).eq('user_id', user_id).execute()
    bot.edit_message_text("Ты вышел из фракции.", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data.startswith('fac_manage_'))
def manage_faction(call):
    bot.answer_callback_query(call.id)
    faction_id = call.data.split('_')[2]
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("Пригласить", callback_data=f"fac_invite_{faction_id}"))
    markup.add(types.InlineKeyboardButton("👢 Выгнать", callback_data=f"fac_kick_menu_{faction_id}"))
    bot.edit_message_text("Управление фракцией:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('fac_invite_'))
def faction_invite_menu(call):
    bot.answer_callback_query(call.id)
    faction_id = call.data.split('_')[2]
    user_id, _ = get_or_create_player(call.from_user)
    existing = supabase.table('quest_alliance_members').select('user_id').eq('alliance_id', faction_id).execute()
    exclude_ids = [m['user_id'] for m in existing.data]
    players = supabase.table('quest_players').select('user_id, users(name)').execute()
    targets = [p for p in players.data if p['user_id'] not in exclude_ids]
    markup = types.InlineKeyboardMarkup()
    for idx, p in enumerate(targets): markup.add(types.InlineKeyboardButton(f"{p['users']['name']}", callback_data=f"inv_{faction_id}_{idx}"))
    bot.edit_message_text("Кого пригласить?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('inv_'))
def send_invite(call):
    bot.answer_callback_query(call.id)
    try:
        parts = call.data.split('_')
        faction_id, idx = parts[1], int(parts[2])
        user_id, _ = get_or_create_player(call.from_user)
        existing = supabase.table('quest_alliance_members').select('user_id').eq('alliance_id', faction_id).execute()
        exclude_ids = [m['user_id'] for m in existing.data]
        players = supabase.table('quest_players').select('user_id, users(name)').execute()
        targets = [p for p in players.data if p['user_id'] not in exclude_ids]
        if idx >= len(targets): return bot.send_message(call.message.chat.id, "Игрок не найден.")
        target_user_id = targets[idx]['user_id']
        u_res = supabase.table('users').select('telegram_id').eq('id', target_user_id).execute()
        target_tg_id = u_res.data[0]['telegram_id'] if u_res.data else None
        existing = supabase.table('quest_alliance_members').select('*').eq('alliance_id', faction_id).eq('user_id', target_user_id).execute()
        if not existing.data:
            supabase.table('quest_alliance_members').insert({'alliance_id': faction_id, 'user_id': target_user_id, 'status': 'pending'}).execute()
        if target_tg_id:
            fac_name = supabase.table('quest_alliances').select('name').eq('id', faction_id).execute().data[0]['name']
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("✅ Принять", callback_data=f"join_fac_{faction_id}"))
            markup.add(types.InlineKeyboardButton("❌ Отклонить", callback_data=f"decline_fac_{faction_id}"))
            try: bot.send_message(target_tg_id, f"🛡 Вас приглашают во фракцию *{fac_name}*!", parse_mode='Markdown', reply_markup=markup)
            except: pass
        bot.edit_message_text("Приглашение отправлено!", call.message.chat.id, call.message.message_id)
    except Exception as e:
        bot.send_message(call.message.chat.id, f"Ошибка: {e}")

@bot.callback_query_handler(func=lambda call: call.data.startswith('fac_kick_menu_'))
def kick_menu(call):
    bot.answer_callback_query(call.id)
    faction_id = call.data.split('_')[3]
    members = supabase.table('quest_alliance_members').select('user_id, users(name)').eq('alliance_id', faction_id).eq('status', 'accepted').execute()
    if not members.data: return bot.send_message(call.message.chat.id, "Некого выгонять.")
    markup = types.InlineKeyboardMarkup()
    for idx, m in enumerate(members.data): 
        markup.add(types.InlineKeyboardButton(f"{m['users']['name']}", callback_data=f"kick_{faction_id}_{idx}"))
    bot.edit_message_text("Кого исключить?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('kick_'))
def do_kick(call):
    bot.answer_callback_query(call.id)
    parts = call.data.split('_')
    faction_id, idx = parts[1], int(parts[2])
    members = supabase.table('quest_alliance_members').select('user_id, users(name)').eq('alliance_id', faction_id).eq('status', 'accepted').execute()
    if idx < len(members.data):
        target = members.data[idx]
        supabase.table('quest_alliance_members').delete().eq('alliance_id', faction_id).eq('user_id', target['user_id']).execute()
        bot.edit_message_text(f"Игрок {target['users']['name']} исключен.", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data.startswith('join_fac_'))
def accept_invite(call):
    bot.answer_callback_query(call.id)
    try:
        faction_id = call.data.split('_')[2]
        user_id, _ = get_or_create_player(call.from_user)
        supabase.table('quest_alliance_members').update({'status': 'accepted'}).eq('alliance_id', faction_id).eq('user_id', user_id).execute()
        fac_name = supabase.table('quest_alliances').select('name').eq('id', faction_id).execute().data[0]['name']
        bot.edit_message_text(f"Ты вступил во фракцию *{fac_name}*!", call.message.chat.id, call.message.message_id, parse_mode='Markdown')
    except Exception as e:
        bot.send_message(call.message.chat.id, f"Ошибка: {e}")

@bot.callback_query_handler(func=lambda call: call.data.startswith('decline_fac_'))
def decline_invite(call):
    bot.answer_callback_query(call.id)
    faction_id = call.data.split('_')[2]
    user_id, _ = get_or_create_player(call.from_user)
    supabase.table('quest_alliance_members').delete().eq('alliance_id', faction_id).eq('user_id', user_id).execute()
    bot.edit_message_text("Ты отклонил приглашение.", call.message.chat.id, call.message.message_id)

# --- КОЛЛЕКТИВНАЯ АТАКА ---
@bot.callback_query_handler(func=lambda call: call.data.startswith('fac_atk_'))
def col_atk_menu(call):
    bot.answer_callback_query(call.id)
    if not is_attacks_enabled(): return bot.send_message(call.message.chat.id, "🕊 Сейчас действует перемирие.")
    faction_id = call.data.split('_')[2]
    markup = types.InlineKeyboardMarkup()
    factions = supabase.table('quest_alliances').select('id, name').neq('id', faction_id).execute()
    for idx, a in enumerate(factions.data): 
        markup.add(types.InlineKeyboardButton(f"🏰 {a['name']}", callback_data=f"colatk_ally_{faction_id}_{idx}"))
    markup.add(types.InlineKeyboardButton("👤 Одиночный игрок", callback_data=f"colatk_solo_{faction_id}_0"))
    bot.edit_message_text("Выбери цель для атаки фракции:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('colatk_ally_'))
def col_atk_init_ally(call):
    bot.answer_callback_query(call.id)
    try:
        parts = call.data.split('_')
        atk_fac, idx = parts[2], int(parts[3])
        user_id, _ = get_or_create_player(call.from_user)
        
        factions = supabase.table('quest_alliances').select('id, name').neq('id', atk_fac).execute()
        if idx >= len(factions.data): return bot.send_message(call.message.chat.id, "Ошибка: фракция не найдена.")
        target_fac = factions.data[idx]['id']
        target_name = factions.data[idx]['name']
        
        atk_res = supabase.table('quest_collective_attacks').insert({'alliance_id': atk_fac, 'target_id': target_fac, 'initiator_id': user_id}).execute()
        atk_id = atk_res.data[0]['id']
        
        threading.Timer(60.0, execute_collective_attack, args=[atk_id, True]).start()
        
        members = supabase.table('quest_alliance_members').select('user_id').eq('alliance_id', atk_fac).eq('status', 'accepted').execute()
        member_ids = [m['user_id'] for m in members.data]
        
        if len(member_ids) <= 1:
            supabase.table('quest_collective_votes').insert({'attack_id': atk_id, 'user_id': user_id}).execute()
            execute_collective_attack(atk_id, True)
            bot.edit_message_text(f"Ты в одиночку атаковал {target_name}!", call.message.chat.id, call.message.message_id)
            return

        users_data = supabase.table('users').select('id, telegram_id').in_('id', member_ids).execute()
        for u in users_data.data:
            if u.get('telegram_id'):
                try:
                    markup = types.InlineKeyboardMarkup()
                    markup.add(types.InlineKeyboardButton("Подтвердить удар", callback_data=f"vote_{atk_id}"))
                    bot.send_message(u['telegram_id'], f"⚔️ Атака на фракцию *{target_name}*! Жми!", parse_mode='Markdown', reply_markup=markup)
                except: pass
        bot.edit_message_text(f"Ожидаем удары по {target_name} (60 сек)...", call.message.chat.id, call.message.message_id)
    except Exception as e:
        bot.send_message(call.message.chat.id, f"Ошибка: {e}")

@bot.callback_query_handler(func=lambda call: call.data.startswith('colatk_solo_'))
def col_atk_init_solo(call):
    bot.answer_callback_query(call.id)
    try:
        parts = call.data.split('_')
        faction_id, page = parts[2], int(parts[3])
        players = supabase.table('quest_players').select('user_id, users(name)').gt('hp', 0).execute()
        
        markup = types.InlineKeyboardMarkup()
        start, end = page * 10, (page * 10) + 10
        for idx, p in enumerate(players.data[start:end]):
            real_idx = start + idx
            markup.add(types.InlineKeyboardButton(f"{p['users']['name']}", callback_data=f"catk_s_{faction_id}_{real_idx}"))
            
        nav = []
        if page > 0: nav.append(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"colatk_solo_{faction_id}_{page-1}"))
        if end < len(players.data): nav.append(types.InlineKeyboardButton("Вперед ➡️", callback_data=f"colatk_solo_{faction_id}_{page+1}"))
        if nav: markup.add(*nav)
        
        bot.edit_message_text(f"Выбери цель (стр. {page+1}):", call.message.chat.id, call.message.message_id, reply_markup=markup)
    except Exception as e:
        bot.send_message(call.message.chat.id, f"Ошибка пагинации: {e}")

@bot.callback_query_handler(func=lambda call: call.data.startswith('catk_s_'))
def col_atk_init_target(call):
    bot.answer_callback_query(call.id)
    try:
        parts = call.data.split('_')
        faction_id, idx = parts[2], int(parts[3])
        user_id, _ = get_or_create_player(call.from_user)
        
        players = supabase.table('quest_players').select('user_id').gt('hp', 0).execute()
        if idx >= len(players.data): return bot.send_message(call.message.chat.id, "Ошибка: игрок не найден.")
        target_id = players.data[idx]['user_id']
        
        atk_res = supabase.table('quest_collective_attacks').insert({'alliance_id': faction_id, 'target_id': target_id, 'initiator_id': user_id}).execute()
        atk_id = atk_res.data[0]['id']
        
        threading.Timer(60.0, execute_collective_attack, args=[atk_id, False]).start()
        
        members = supabase.table('quest_alliance_members').select('user_id').eq('alliance_id', faction_id).eq('status', 'accepted').execute()
        member_ids = [m['user_id'] for m in members.data]
        
        if len(member_ids) <= 1:
            supabase.table('quest_collective_votes').insert({'attack_id': atk_id, 'user_id': user_id}).execute()
            execute_collective_attack(atk_id, False)
            bot.edit_message_text("Ты в одиночку напал на игрока!", call.message.chat.id, call.message.message_id)
            return

        users_data = supabase.table('users').select('id, telegram_id').in_('id', member_ids).execute()
        for u in users_data.data:
            if u.get('telegram_id'):
                try:
                    markup = types.InlineKeyboardMarkup()
                    markup.add(types.InlineKeyboardButton("Подтвердить удар", callback_data=f"vote_{atk_id}"))
                    bot.send_message(u['telegram_id'], f"⚔️ Твоя фракция объявила атаку! 1 минута на подтверждение.", reply_markup=markup)
                except: pass
        bot.edit_message_text("Ожидаем удары (60 сек)...", call.message.chat.id, call.message.message_id)
    except Exception as e:
        bot.send_message(call.message.chat.id, f"Ошибка при выборе цели: {e}")

def execute_collective_attack(attack_id, is_alliance_target):
    try:
        atk = supabase.table('quest_collective_attacks').select('*').eq('id', attack_id).execute().data
        if not atk: return 
        attack = atk[0]
        
        votes = supabase.table('quest_collective_votes').select('user_id').eq('attack_id', attack_id).execute()
        if not votes.data: 
            supabase.table('quest_collective_attacks').delete().eq('id', attack_id).execute()
            return
            
        voter_ids = [v['user_id'] for v in votes.data]
        total_damage = 0
        total_pierce = 0
        for vid in voter_ids:
            s, p = get_player_stats(vid)
            total_damage += s
            total_pierce += p
            
        if is_alliance_target:
            def_members = supabase.table('quest_alliance_members').select('user_id').eq('alliance_id', attack['target_id']).execute()
            if def_members.data:
                defenders = supabase.table('quest_players').select('user_id, defense, hp').in_('user_id', [m['user_id'] for m in def_members.data]).execute()
                if defenders.data:
                    total_defense = sum(d['defense'] for d in defenders.data)
                    effective_armor = max(0, total_defense - total_pierce)
                    net_damage = max(0, total_damage - effective_armor)
                    dmg_per_player = math.ceil(net_damage / len(defenders.data)) if net_damage > 0 else 0
                    
                    if dmg_per_player > 0:
                        for d in defenders.data:
                            new_hp = max(0, d['hp'] - dmg_per_player)
                            new_stat = 'wounded' if new_hp <= 0 else 'alive'
                            supabase.table('quest_players').update({'hp': new_hp, 'status': new_stat}).eq('user_id', d['user_id']).execute()
                        log_event(f"🔥 *ВОЙНА ФРАКЦИЙ!* Урон: {total_damage}. Пробито брони: {total_pierce}. Урон по HP: {dmg_per_player} каждому.")
                    else:
                        log_event(f"🛡 *Атака фракции провалилась!* Броня выдержала удар (Урон: {total_damage}, Броня: {total_defense}).")
        else:
            defender = supabase.table('quest_players').select('*').eq('user_id', attack['target_id']).execute().data
            if defender:
                defender = defender[0]
                effective_armor = max(0, defender['defense'] - total_pierce)
                damage = max(0, total_damage - effective_armor)
                if damage > 0:
                    new_hp = max(0, defender['hp'] - damage)
                    new_stat = 'wounded' if new_hp <= 0 else 'alive'
                    supabase.table('quest_players').update({'hp': new_hp, 'status': new_stat}).eq('user_id', attack['target_id']).execute()
                    log_event(f"🔥 *Сокрушительный удар фракции!* Игрок получил {damage} урона. Осталось HP: {new_hp}.")
                else:
                    log_event(f"🛡 *Атака фракции провалилась!* Броня игрока выдержала удар.")
        
        supabase.table('quest_collective_attacks').delete().eq('id', attack_id).execute()
    except Exception as e:
        print(f"Ошибка выполнения атаки: {e}")

@bot.callback_query_handler(func=lambda call: call.data.startswith('vote_'))
def col_atk_vote(call):
    bot.answer_callback_query(call.id)
    try:
        attack_id = call.data.split('_')[1]
        user_id, _ = get_or_create_player(call.from_user)
        
        atk = supabase.table('quest_collective_attacks').select('*').eq('id', attack_id).execute().data
        if not atk: return bot.send_message(call.message.chat.id, "⏳ Время атаки истекло.")
        
        existing = supabase.table('quest_collective_votes').select('*').eq('attack_id', attack_id).eq('user_id', user_id).execute()
        if existing.data: return bot.send_message(call.message.chat.id, "Ты уже подтвердил удар.")

        try:
            supabase.table('quest_collective_votes').insert({'attack_id': attack_id, 'user_id': user_id}).execute()
        except Exception:
            return bot.send_message(call.message.chat.id, "Атака уже завершилась.")

        attack = atk[0]
        members = supabase.table('quest_alliance_members').select('user_id').eq('alliance_id', attack['alliance_id']).eq('status', 'accepted').execute()
        votes = supabase.table('quest_collective_votes').select('user_id').eq('attack_id', attack_id).execute()

        if len(votes.data) >= len(members.data):
            is_ally = supabase.table('quest_alliances').select('id').eq('id', attack['target_id']).execute().data
            execute_collective_attack(attack_id, bool(is_ally))
            bot.edit_message_text("✅ Все собрались! Удар нанесен.", call.message.chat.id, call.message.message_id)
        else:
            bot.edit_message_text(f"⏳ Ждем остальных... ({len(votes.data)}/{len(members.data)})", call.message.chat.id, call.message.message_id)
    except Exception as e:
        bot.send_message(call.message.chat.id, f"Ошибка: {e}")

# --- ПАНЕЛЬ МАСТЕРА ---
@bot.message_handler(func=lambda message: message.text == '👑 Мастер' and message.from_user.id == MASTER_TG_ID)
def master_panel(message):
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("💀 Убить", callback_data="master_kill"))
    markup.add(types.InlineKeyboardButton("❤️ Воскресить", callback_data="master_revive"))
    markup.add(types.InlineKeyboardButton("⚖️ Управление миссиями", callback_data="master_missions_manage"))
    markup.add(types.InlineKeyboardButton("🎁 Выдать предмет", callback_data="master_give"))
    markup.add(types.InlineKeyboardButton("📜 Выдать миссию", callback_data="master_mission"))
    markup.add(types.InlineKeyboardButton("🛠 Изменить статы", callback_data="master_stats"))
    markup.add(types.InlineKeyboardButton("✏️ Изменить имя", callback_data="master_rename"))
    markup.add(types.InlineKeyboardButton("👤 Привязка ролей", callback_data="master_bind"))
    markup.add(types.InlineKeyboardButton("🕊 Перемирие", callback_data="master_peace"))
    markup.add(types.InlineKeyboardButton("🛡 Управление фракциями", callback_data="master_faction_manage"))
    markup.add(types.InlineKeyboardButton("🖼 Установить аватар", callback_data="master_set_avatar"))
    markup.add(types.InlineKeyboardButton("📜 Установить историю", callback_data="master_set_history"))
    markup.add(types.InlineKeyboardButton("⚙️ Лог-Чат", callback_data="master_set_log"))
    bot.send_message(message.chat.id, "Панель Мастера:", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == 'master_peace' and call.from_user.id == MASTER_TG_ID)
def master_toggle_peace(call):
    bot.answer_callback_query(call.id)
    current = is_attacks_enabled()
    new_val = 'false' if current else 'true'
    supabase.table('quest_settings').update({'value': new_val}).eq('key', 'attacks_enabled').execute()
    
    status_text = "выключен (атаки разрешены)" if new_val == 'true' else "включен (атаки запрещены)"
    bot.edit_message_text(f"🕊 Режим перемирия {status_text}.", call.message.chat.id, call.message.message_id)
    if new_val == 'false':
        log_event(f"🕊 *Мастер объявил перемирие.* Атаки запрещены.")

@bot.callback_query_handler(func=lambda call: call.data == 'master_rename' and call.from_user.id == MASTER_TG_ID)
def master_rename_menu(call):
    bot.answer_callback_query(call.id)
    players = supabase.table('users').select('id, name').execute()
    markup = types.InlineKeyboardMarkup()
    for idx, p in enumerate(players.data): 
        markup.add(types.InlineKeyboardButton(f"{p['name']}", callback_data=f"ren_{idx}"))
    temp_master_data['rename_list'] = [p['id'] for p in players.data]
    bot.edit_message_text("Кому изменить имя?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('ren_') and call.from_user.id == MASTER_TG_ID)
def master_rename_ask(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[1])
    targets = temp_master_data.get('rename_list', [])
    if idx < len(targets):
        temp_master_data['rename_target'] = targets[idx]
        msg = bot.send_message(call.message.chat.id, "Введи новое имя:")
        bot.register_next_step_handler(msg, master_rename_save)

def master_rename_save(message):
    target_id = temp_master_data.get('rename_target')
    if target_id:
        supabase.table('users').update({'name': message.text}).eq('id', target_id).execute()
        bot.send_message(message.chat.id, "Имя обновлено!", reply_markup=get_main_keyboard(message.from_user.id))

@bot.callback_query_handler(func=lambda call: call.data == 'master_bind' and call.from_user.id == MASTER_TG_ID)
def master_bind_menu(call):
    bot.answer_callback_query(call.id)
    users = supabase.table('users').select('id, name, telegram_id').not_.is_('telegram_id', 'null').execute()
    markup = types.InlineKeyboardMarkup()
    for idx, u in enumerate(users.data):
        markup.add(types.InlineKeyboardButton(f"{u['name']} (TG)", callback_data=f"binduser_{idx}"))
    temp_master_data['bind_users'] = [u['id'] for u in users.data]
    bot.edit_message_text("Выбери аккаунт Telegram:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('binduser_') and call.from_user.id == MASTER_TG_ID)
def master_bind_choose_npc(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[1])
    users = temp_master_data.get('bind_users', [])
    if idx >= len(users): return
    temp_master_data['bind_target_user'] = users[idx]
    
    npcs = supabase.table('users').select('id, name').is_('telegram_id', 'null').execute()
    if not npcs.data: return bot.edit_message_text("Нет свободных персонажей.", call.message.chat.id, call.message.message_id)
    
    markup = types.InlineKeyboardMarkup()
    for i, n in enumerate(npcs.data):
        markup.add(types.InlineKeyboardButton(f"{n['name']}", callback_data=f"bindnpc_{i}"))
    temp_master_data['bind_npcs'] = [n['id'] for n in npcs.data]
    bot.edit_message_text("Выбери персонажа:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('bindnpc_') and call.from_user.id == MASTER_TG_ID)
def master_bind_do(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[1])
    target_user_id = temp_master_data.get('bind_target_user')
    npcs = temp_master_data.get('bind_npcs', [])
    
    if idx < len(npcs) and target_user_id:
        npc_id = npcs[idx]
        u_res = supabase.table('users').select('telegram_id').eq('id', target_user_id).execute()
        if not u_res.data: return bot.edit_message_text("Ошибка: игрок не найден.", call.message.chat.id, call.message.message_id)
        tg_id = u_res.data[0]['telegram_id']
        
        try:
            # 1. Отвязываем telegram_id от старого аккаунта (он становится "спящим")
            supabase.table('users').update({'telegram_id': None}).eq('id', target_user_id).execute()
            
            # 2. Привязываем telegram_id к новому персонажу
            supabase.table('users').update({'telegram_id': tg_id}).eq('id', npc_id).execute()
            
            bot.edit_message_text(f"✅ Успешно! Теперь ты играешь за нового персонажа. Нажми /start", call.message.chat.id, call.message.message_id)
        except Exception as e:
            bot.edit_message_text(f"❌ Ошибка привязки: {e}", call.message.chat.id, call.message.message_id)
    else:
        bot.edit_message_text("Ошибка: данные устарели, попробуй заново.", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data == 'master_kill' and call.from_user.id == MASTER_TG_ID)
def master_kill_menu(call):
    bot.answer_callback_query(call.id)
    all_players = supabase.table('quest_players').select('user_id, users(name)').neq('status', 'dead').execute()
    markup = types.InlineKeyboardMarkup()
    for p in all_players.data: markup.add(types.InlineKeyboardButton(f"Убить {p['users']['name']}", callback_data=f"mkill_{p['user_id']}"))
    bot.edit_message_text("Кого казнить?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('mkill_') and call.from_user.id == MASTER_TG_ID)
def master_do_kill(call):
    bot.answer_callback_query(call.id)
    uid = call.data.split('_')[1]
    supabase.table('quest_players').update({'status': 'dead', 'hp': 0}).eq('user_id', uid).execute()
    bot.edit_message_text("Игрок казнен.", call.message.chat.id, call.message.message_id)
    log_event(f"💀 *Мастер* вынес смертный приговор.")

@bot.callback_query_handler(func=lambda call: call.data == 'master_revive' and call.from_user.id == MASTER_TG_ID)
def master_revive_menu(call):
    bot.answer_callback_query(call.id)
    players = supabase.table('quest_players').select('user_id, users(name)').in_('status', ['dead', 'wounded']).execute()
    if not players.data: return bot.edit_message_text("Некого воскрешать.", call.message.chat.id, call.message.message_id)
    markup = types.InlineKeyboardMarkup()
    for p in players.data: markup.add(types.InlineKeyboardButton(f"Воскресить {p['users']['name']}", callback_data=f"mrev_{p['user_id']}"))
    bot.edit_message_text("Кого воскресить?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('mrev_') and call.from_user.id == MASTER_TG_ID)
def master_do_revive(call):
    bot.answer_callback_query(call.id)
    uid = call.data.split('_')[1]
    supabase.table('quest_players').update({'status': 'alive', 'hp': 10}).eq('user_id', uid).execute()
    bot.edit_message_text("Игрок исцелен (10 HP).", call.message.chat.id, call.message.message_id)
    log_event(f"✨ *Мастер* даровал исцеление!")

@bot.callback_query_handler(func=lambda call: call.data == 'master_stats' and call.from_user.id == MASTER_TG_ID)
def master_stats_menu(call):
    bot.answer_callback_query(call.id)
    players = supabase.table('quest_players').select('user_id, users(name)').execute()
    markup = types.InlineKeyboardMarkup()
    for p in players.data: markup.add(types.InlineKeyboardButton(f"{p['users']['name']}", callback_data=f"mstat_{p['user_id']}"))
    bot.edit_message_text("Кому изменить характеристики?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('mstat_') and call.from_user.id == MASTER_TG_ID)
def master_stats_choose(call):
    bot.answer_callback_query(call.id)
    target_id = call.data.split('_')[1]
    temp_master_data['stat_target'] = target_id
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("HP", callback_data="chstat_hp"), types.InlineKeyboardButton("Сила", callback_data="chstat_str"))
    markup.add(types.InlineKeyboardButton("Броня", callback_data="chstat_def"), types.InlineKeyboardButton("Талеры", callback_data="chstat_mon"))
    bot.edit_message_text("Какой параметр изменить?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('chstat_') and call.from_user.id == MASTER_TG_ID)
def master_stats_ask(call):
    bot.answer_callback_query(call.id)
    stat = call.data.split('_')[1]
    temp_master_data['stat_type'] = stat
    msg = bot.send_message(call.message.chat.id, "Введи новое значение (целое число):")
    bot.register_next_step_handler(msg, master_stats_apply)

def master_stats_apply(message):
    try:
        val = int(message.text)
        target_id = temp_master_data.get('stat_target')
        stat = temp_master_data.get('stat_type')
        if not target_id or not stat: return bot.send_message(message.chat.id, "Ошибка.")
        field = {'hp': 'hp', 'str': 'strength', 'def': 'defense', 'mon': 'star_thalers'}.get(stat)
        if field:
            supabase.table('quest_players').update({field: val}).eq('user_id', target_id).execute()
            bot.send_message(message.chat.id, f"Параметр {field} обновлен на {val}.", reply_markup=get_main_keyboard(message.from_user.id))
    except ValueError:
        bot.send_message(message.chat.id, "Введи число!", reply_markup=get_main_keyboard(message.from_user.id))

@bot.callback_query_handler(func=lambda call: call.data == 'master_faction_manage' and call.from_user.id == MASTER_TG_ID)
def master_faction_menu(call):
    bot.answer_callback_query(call.id)
    factions = supabase.table('quest_alliances').select('id, name').execute()
    markup = types.InlineKeyboardMarkup()
    for f in factions.data: markup.add(types.InlineKeyboardButton(f"{f['name']}", callback_data=f"mfac_{f['id']}"))
    bot.edit_message_text("Выбери фракцию:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('mfac_') and call.from_user.id == MASTER_TG_ID)
def master_faction_action(call):
    bot.answer_callback_query(call.id)
    faction_id = call.data.split('_')[1]
    temp_master_data['faction_id'] = faction_id
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("Добавить игрока", callback_data="mfa_add"))
    markup.add(types.InlineKeyboardButton("Удалить игрока", callback_data="mfr_rem"))
    bot.edit_message_text("Действие с фракцией:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == 'mfa_add' and call.from_user.id == MASTER_TG_ID)
def master_faction_add_menu(call):
    bot.answer_callback_query(call.id)
    faction_id = temp_master_data.get('faction_id')
    if not faction_id: return bot.send_message(call.message.chat.id, "Ошибка: фракция не выбрана.")
    existing = supabase.table('quest_alliance_members').select('user_id').eq('alliance_id', faction_id).execute()
    exclude_ids = [m['user_id'] for m in existing.data]
    players = supabase.table('quest_players').select('user_id, users(name)').execute()
    targets = [p for p in players.data if p['user_id'] not in exclude_ids]
    temp_master_data['mf_targets'] = [p['user_id'] for p in targets]
    markup = types.InlineKeyboardMarkup()
    for idx, p in enumerate(targets): markup.add(types.InlineKeyboardButton(f"{p['users']['name']}", callback_data=f"mfadd_{idx}"))
    bot.edit_message_text("Кого добавить?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('mfadd_') and call.from_user.id == MASTER_TG_ID)
def master_faction_add_do(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[1])
    targets = temp_master_data.get('mf_targets', [])
    faction_id = temp_master_data.get('faction_id')
    if idx < len(targets) and faction_id:
        try:
            supabase.table('quest_alliance_members').insert({'alliance_id': faction_id, 'user_id': targets[idx], 'status': 'accepted'}).execute()
            bot.edit_message_text("✅ Игрок добавлен.", call.message.chat.id, call.message.message_id)
        except Exception as e:
            bot.edit_message_text(f"❌ Ошибка добавления: {e}", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data == 'mfr_rem' and call.from_user.id == MASTER_TG_ID)
def master_faction_rem_menu(call):
    bot.answer_callback_query(call.id)
    faction_id = temp_master_data.get('faction_id')
    if not faction_id: return bot.send_message(call.message.chat.id, "Ошибка: фракция не выбрана.")
    members = supabase.table('quest_alliance_members').select('user_id, users(name)').eq('alliance_id', faction_id).execute()
    temp_master_data['mf_members'] = [m['user_id'] for m in members.data]
    markup = types.InlineKeyboardMarkup()
    for idx, m in enumerate(members.data): markup.add(types.InlineKeyboardButton(f"{m['users']['name']}", callback_data=f"mfrem_{idx}"))
    bot.edit_message_text("Кого удалить?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('mfrem_') and call.from_user.id == MASTER_TG_ID)
def master_faction_rem_do(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[1])
    members = temp_master_data.get('mf_members', [])
    faction_id = temp_master_data.get('faction_id')
    if idx < len(members) and faction_id:
        try:
            supabase.table('quest_alliance_members').delete().eq('alliance_id', faction_id).eq('user_id', members[idx]).execute()
            bot.edit_message_text("✅ Игрок удален.", call.message.chat.id, call.message.message_id)
        except Exception as e:
            bot.edit_message_text(f"❌ Ошибка удаления: {e}", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data == 'master_mission' and call.from_user.id == MASTER_TG_ID)
def master_mission_menu(call):
    bot.answer_callback_query(call.id)
    players = supabase.table('quest_players').select('user_id, users(name)').execute()
    markup = types.InlineKeyboardMarkup()
    for p in players.data: markup.add(types.InlineKeyboardButton(f"{p['users']['name']}", callback_data=f"mmiss_{p['user_id']}"))
    bot.edit_message_text("Кому выдать миссию?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('mmiss_') and call.from_user.id == MASTER_TG_ID)
def master_mission_ask(call):
    bot.answer_callback_query(call.id)
    target_id = call.data.split('_')[1]
    temp_master_data['mission_target'] = target_id
    msg = bot.send_message(call.message.chat.id, "Напиши текст миссии:")
    bot.register_next_step_handler(msg, master_mission_save)

def master_mission_save(message):
    target_id = temp_master_data.get('mission_target')
    if target_id:
        supabase.table('quest_missions').insert({'user_id': target_id, 'text': message.text}).execute()
        bot.send_message(message.chat.id, "Миссия выдана!", reply_markup=get_main_keyboard(message.from_user.id))

@bot.callback_query_handler(func=lambda call: call.data == 'master_missions_manage' and call.from_user.id == MASTER_TG_ID)
def master_missions_manage(call):
    bot.answer_callback_query(call.id)
    res = supabase.table('quest_missions').select('*, users(name)').eq('status', 'review').execute()
    if not res.data: return bot.edit_message_text("Нет миссий на проверке.", call.message.chat.id, call.message.message_id)
    
    temp_master_data['m_manage_list'] = [m['id'] for m in res.data]
    
    markup = types.InlineKeyboardMarkup()
    for idx, m in enumerate(res.data):
        name = m['users']['name']
        text = m['text'][:20] + "..." if len(m['text']) > 20 else m['text']
        markup.add(types.InlineKeyboardButton(f"{name}: {text}", callback_data=f"m_chk_{idx}"))
    bot.edit_message_text("Выбери миссию для проверки:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('m_chk_') and call.from_user.id == MASTER_TG_ID)
def master_mission_check(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[2])
    missions = temp_master_data.get('m_manage_list', [])
    if idx >= len(missions): return bot.send_message(call.message.chat.id, "Ошибка: миссия не найдена.")
    
    mission_id = missions[idx]
    mission = supabase.table('quest_missions').select('*, users(name)').eq('id', mission_id).execute().data[0]
    
    text = f"📜 Миссия игрока *{mission['users']['name']}*:\n\n_{mission['text']}_"
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("✅ Принять", callback_data=f"m_acc_{idx}"))
    markup.add(types.InlineKeyboardButton("❌ Отклонить", callback_data=f"m_rej_{idx}"))
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup, parse_mode='Markdown')

@bot.callback_query_handler(func=lambda call: call.data.startswith('m_acc_') and call.from_user.id == MASTER_TG_ID)
def master_mission_accept(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[2])
    missions = temp_master_data.get('m_manage_list', [])
    if idx >= len(missions): return bot.send_message(call.message.chat.id, "Ошибка.")
    
    mission_id = missions[idx]
    mission = supabase.table('quest_missions').select('user_id').eq('id', mission_id).execute().data[0]
    supabase.table('quest_missions').update({'status': 'completed'}).eq('id', mission_id).execute()
    
    u_res = supabase.table('users').select('telegram_id').eq('id', mission['user_id']).execute()
    if u_res.data and u_res.data[0]['telegram_id']:
        try: bot.send_message(u_res.data[0]['telegram_id'], "✅ Мастер принял твою миссию!")
        except: pass
    bot.edit_message_text("Миссия принята.", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data.startswith('m_rej_') and call.from_user.id == MASTER_TG_ID)
def master_mission_reject(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[2])
    missions = temp_master_data.get('m_manage_list', [])
    if idx >= len(missions): return bot.send_message(call.message.chat.id, "Ошибка.")
    
    mission_id = missions[idx]
    supabase.table('quest_missions').update({'status': 'active'}).eq('id', mission_id).execute()
    bot.edit_message_text("Миссия отклонена (возвращена игроку).", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data == 'master_give' and call.from_user.id == MASTER_TG_ID)
def master_give_menu(call):
    bot.answer_callback_query(call.id)
    items = supabase.table('quest_items').select('*').execute()
    if not items.data: return bot.send_message(call.message.chat.id, "Сначала создай предмет!")
    markup = types.InlineKeyboardMarkup()
    for idx, it in enumerate(items.data): markup.add(types.InlineKeyboardButton(f"{it['name']}", callback_data=f"giveitem_{idx}"))
    bot.edit_message_text("Какой предмет выдать?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('giveitem_') and call.from_user.id == MASTER_TG_ID)
def master_give_choose_player(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[1])
    all_players = supabase.table('quest_players').select('user_id, users(name)').execute()
    markup = types.InlineKeyboardMarkup()
    for p in all_players.data: markup.add(types.InlineKeyboardButton(f"Кому: {p['users']['name']}", callback_data=f"giveplayer_{idx}_{p['user_id']}"))
    bot.edit_message_text("Кому выдать?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('giveplayer_') and call.from_user.id == MASTER_TG_ID)
def master_give_do(call):
    bot.answer_callback_query(call.id)
    parts = call.data.split('_')
    idx, user_id = int(parts[1]), parts[2]
    items = supabase.table('quest_items').select('*').execute().data
    if idx < len(items):
        supabase.table('quest_inventory').insert({'user_id': user_id, 'item_id': items[idx]['id']}).execute()
        bot.edit_message_text("Предмет в инвентаре.", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data == 'master_set_avatar' and call.from_user.id == MASTER_TG_ID)
def master_avatar_start(call):
    bot.answer_callback_query(call.id)
    bot.send_message(call.message.chat.id, "Отправь мне картинку (фото).")
    bot.register_next_step_handler(call.message, master_avatar_get_photo)

def master_avatar_get_photo(message):
    if not message.photo: return bot.send_message(message.chat.id, "Это не фото.")
    file_id = message.photo[-1].file_id
    temp_avatars[message.chat.id] = file_id
    players = supabase.table('quest_players').select('user_id, users(name)').execute()
    markup = types.InlineKeyboardMarkup()
    for idx, p in enumerate(players.data): markup.add(types.InlineKeyboardButton(f"{p['users']['name']}", callback_data=f"setav_{idx}"))
    bot.send_message(message.chat.id, "Кому установить?", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('setav_') and call.from_user.id == MASTER_TG_ID)
def master_avatar_save(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[1])
    file_id = temp_avatars.get(call.message.chat.id)
    players = supabase.table('quest_players').select('user_id').execute()
    if idx < len(players.data) and file_id:
        supabase.table('quest_players').update({'avatar_id': file_id}).eq('user_id', players.data[idx]['user_id']).execute()
        bot.edit_message_text("Аватар обновлен.", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data == 'master_set_history' and call.from_user.id == MASTER_TG_ID)
def master_history_start(call):
    bot.answer_callback_query(call.id)
    bot.send_message(call.message.chat.id, "Напиши текст истории для персонажа:")
    bot.register_next_step_handler(call.message, master_history_save)

def master_history_save(message):
    history_text = message.text
    players = supabase.table('quest_players').select('user_id, users(name)').execute()
    markup = types.InlineKeyboardMarkup()
    for idx, p in enumerate(players.data): 
        temp_avatars[f"hist_{idx}"] = history_text
        markup.add(types.InlineKeyboardButton(f"Кому: {p['users']['name']}", callback_data=f"sethist_{idx}"))
    bot.send_message(message.chat.id, "Кому установить эту историю?", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('sethist_') and call.from_user.id == MASTER_TG_ID)
def master_history_apply(call):
    bot.answer_callback_query(call.id)
    idx = int(call.data.split('_')[1])
    hist_text = temp_avatars.get(f"hist_{idx}")
    players = supabase.table('quest_players').select('user_id').execute()
    if idx < len(players.data) and hist_text:
        supabase.table('quest_players').update({'history': hist_text}).eq('user_id', players.data[idx]['user_id']).execute()
        bot.edit_message_text("История успешно обновлена.", call.message.chat.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data == 'master_set_log' and call.from_user.id == MASTER_TG_ID)
def master_log_setup(call):
    bot.answer_callback_query(call.id)
    bot.send_message(call.message.chat.id, "Отправь ID чата для логов.")
    bot.register_next_step_handler(call.message, master_log_save)

def master_log_save(message):
    supabase.table('quest_settings').update({'value': message.text.strip()}).eq('key', 'log_chat_id').execute()
    bot.send_message(message.chat.id, "Лог-чат настроен!")

# --- ИНВЕНТАРЬ ---
@bot.message_handler(func=lambda message: message.text == '🎒 Инвентарь')
def inventory(message):
    user_id, _ = get_or_create_player(message.from_user)
    res = supabase.table('quest_inventory').select('*, quest_items(*)').eq('user_id', user_id).execute()
    if not res.data: return bot.send_message(message.chat.id, "Инвентарь пуст.")
    text = "🎒 *Твой инвентарь:*\n\n"
    markup = types.InlineKeyboardMarkup()
    for item in res.data:
        it = item['quest_items']
        eq = "✅" if item['is_equipped'] else ""
        
        bonuses = []
        if it.get('attack_bonus'): bonuses.append(f"⚔️+{it['attack_bonus']} Сила")
        if it.get('defense_bonus'): bonuses.append(f"🛡+{it['defense_bonus']} Броня")
        if it.get('armor_pierce'): bonuses.append(f"🩸Пробитие {it['armor_pierce']}")
        
        bonus_text = ", ".join(bonuses) if bonuses else "Без бонусов"
        text += f"▪️ *{it['name']}* {eq}\n_{it.get('description') or 'Без описания'}_\n({bonus_text})\n\n"
        
        if not item['is_equipped']: 
            markup.add(types.InlineKeyboardButton(f"Надеть {it['name']}", callback_data=f"equip_{item['id']}"))
            
    bot.send_message(message.chat.id, text, parse_mode='Markdown', reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('equip_'))
def equip_item(call):
    bot.answer_callback_query(call.id)
    inv_id = call.data.split('_')[1]
    supabase.table('quest_inventory').update({'is_equipped': True}).eq('id', inv_id).execute()
    bot.edit_message_text("Предмет надет.", call.message.chat.id, call.message.message_id)

# --- ВПИСЧИКИ КОММУНЫ ---

def is_curator(tg_id):
    if tg_id == MASTER_TG_ID: return True
    res = supabase.table('commune_curators').select('telegram_id').eq('telegram_id', tg_id).execute()
    return len(res.data) > 0

@bot.message_handler(commands=['guest'])
def add_guest(message):
    try:
        if not is_curator(message.from_user.id):
            return bot.reply_to(message, "⛔ Только кураторы коммуны могут запускать голосование.")
            
        args = message.text.split()
        if len(args) < 3:
            return bot.reply_to(message, "Использование: `/guest @username <дней|permanent>`\nПример: `/guest @ivan 5` или `/guest @ivan permanent`", parse_mode='Markdown')
            
        username = args[1]
        if not username.startswith('@'):
            username = '@' + username
            
        duration = args[2]
        is_permanent = False
        days = 0
        
        if duration.lower() == 'permanent':
            if message.from_user.id != MASTER_TG_ID:
                return bot.reply_to(message, "⛔ Только Мастер может установить бессрочное пребывание.")
            is_permanent = True
        else:
            try:
                days = int(duration)
            except ValueError:
                return bot.reply_to(message, "❌ Укажи количество дней (число) или 'permanent'.")
                
        guest_id = str(uuid.uuid4())
        guest_data = {
            'id': guest_id,
            'username': username,
            'curator_id': message.from_user.id,
            'status': 'voting',
            'is_permanent': is_permanent
        }
        
        supabase.table('commune_guests').insert(guest_data).execute()
        
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("✅ Да", callback_data=f"vote:yes:{guest_id}"))
        markup.add(types.InlineKeyboardButton("💡 Да, аргумент", callback_data=f"vote:yes_arg:{guest_id}"))
        markup.add(types.InlineKeyboardButton("❌ Нет, аргумент", callback_data=f"vote:no_arg:{guest_id}"))
        
        # Используем HTML вместо Markdown
        text = (f"🏠 <b>Голосование за впис:</b> {username}\n"
                f"Куратор: <a href='tg://user?id={message.from_user.id}'>{message.from_user.first_name}</a>\n"
                f"Срок: {'Бессрочно' if is_permanent else f'{days} дн.'}\n\n"
                f"⏳ Таймер: 3 часа.")
                
        msg = bot.send_message(message.chat.id, text, parse_mode='HTML', reply_markup=markup)
        supabase.table('commune_guests').update({'message_id': msg.message_id}).eq('id', guest_id).execute()
        
        threading.Timer(10800, process_vote_result, args=[guest_id, message.chat.id, days]).start()
        
    except Exception as e:
        bot.reply_to(message, f"💥 ОШИБКА: {str(e)}")
        
@bot.callback_query_handler(func=lambda call: call.data.startswith('vote:'))
def handle_guest_vote(call):
    bot.answer_callback_query(call.id)
    parts = call.data.split(':')
    vote_type = parts[1]
    guest_id = parts[2]
    
    if vote_type == 'yes':
        bot.send_message(call.message.chat.id, f"✅ {call.from_user.first_name} проголосовал ЗА.")
    elif vote_type == 'yes_arg':
        msg = bot.send_message(call.message.chat.id, f"💡 {call.from_user.first_name}, напиши свой аргумент на улучшение (следующим сообщением):")
        bot.register_next_step_handler(msg, save_pro_argument, guest_id)
    elif vote_type == 'no_arg':
        msg = bot.send_message(call.message.chat.id, f"❌ {call.from_user.first_name}, напиши аргумент ПРОТИВ (следующим сообщением):")
        bot.register_next_step_handler(msg, save_contra_argument, guest_id, call.message.chat.id)
        
def save_pro_argument(message, guest_id):
    supabase.table('commune_guests').update({'pro_argument': message.text}).eq('id', guest_id).execute()
    bot.send_message(message.chat.id, "Аргумент 'За' сохранен.")

def save_contra_argument(message, guest_id, chat_id):
    # Обновляем статус на "отклонен" сразу
    supabase.table('commune_guests').update({'contra_argument': message.text, 'status': 'rejected'}).eq('id', guest_id).execute()
    bot.send_message(message.chat.id, "❌ Аргумент 'Против' сохранен. Гость отклонен.")
    
    guest_data = supabase.table('commune_guests').select('message_id').eq('id', guest_id).execute().data[0]
    if guest_data and guest_data.get('message_id'):
        try: 
            bot.edit_message_text("❌ Голосование отменено. Поступил аргумент против.", chat_id, guest_data['message_id'])
        except: pass

def process_vote_result(guest_id, chat_id, days):
    res = supabase.table('commune_guests').select('*').eq('id', guest_id).execute()
    if not res.data: return
    guest = res.data[0]
    
    if guest['status'] != 'voting': return 
    
    now = datetime.now(timezone.utc)
    end_date = None if guest['is_permanent'] else (now + timedelta(days=days)).isoformat()
    
    supabase.table('commune_guests').update({
        'status': 'active',
        'start_date': now.isoformat(),
        'end_date': end_date
    }).eq('id', guest_id).execute()
    
    # Переводим на HTML
    text = f"✅ <b>Голосование завершено!</b>\nГость {guest['username']} принят на {'бессрочно' if guest['is_permanent'] else f'{days} дн.'}"
    bot.send_message(chat_id, text, parse_mode='HTML')
    if guest.get('message_id'):
        try: bot.edit_message_text(text, chat_id, guest['message_id'], parse_mode='HTML')
        except: pass
            
# Фоновый поток для напоминаний
def check_guest_expirations():
    while True:
        try:
            now = datetime.now(timezone.utc)
            warning_date = (now + timedelta(days=2)).isoformat()
            res = supabase.table('commune_guests').select('*').eq('status', 'active').eq('is_permanent', False).lte('end_date', warning_date).gte('end_date', now.isoformat()).execute()
            
            for guest in res.data:
                try:
                    bot.send_message(MASTER_TG_ID, f"⚠️ У гостя {guest['username']} впис заканчивается {guest['end_date'][:10]}! Продлить или выселить?")
                except: pass
        except Exception as e:
            print(f"Error in reminder thread: {e}")
        time.sleep(86400) # Проверка раз в сутки

threading.Thread(target=check_guest_expirations, daemon=True).start()

# --- ВЕБ-СЕРВЕР ---
# --- ВПИСЧИКИ КОММУНЫ ---

def is_curator(tg_id):
    if tg_id == MASTER_TG_ID: return True
    res = supabase.table('commune_curators').select('telegram_id').eq('telegram_id', tg_id).execute()
    return len(res.data) > 0

@bot.message_handler(commands=['guest'])
def add_guest(message):
    if not is_curator(message.from_user.id):
        return bot.reply_to(message, "⛔ Только кураторы коммуны могут запускать голосование.")
        
    args = message.text.split()
    if len(args) < 3:
        return bot.reply_to(message, "Использование: `/guest @username <дней|permanent>`\nПример: `/guest @ivan 5` или `/guest @ivan permanent`", parse_mode='Markdown')
        
    username = args[1]
    if not username.startswith('@'):
        username = '@' + username
        
    duration = args[2]
    is_permanent = False
    days = 0
    
    if duration.lower() == 'permanent':
        if message.from_user.id != MASTER_TG_ID:
            return bot.reply_to(message, "⛔ Только Мастер может установить бессрочное пребывание.")
        is_permanent = True
    else:
        try:
            days = int(duration)
        except ValueError:
            return bot.reply_to(message, "❌ Укажи количество дней (число) или 'permanent'.")
            
    # Генерируем ID прямо в Python, чтобы не зависеть от ответа базы
    guest_id = str(uuid.uuid4())
    guest_data = {
        'id': guest_id,
        'username': username,
        'curator_id': message.from_user.id,
        'status': 'voting',
        'is_permanent': is_permanent
    }
    
    try:
        supabase.table('commune_guests').insert(guest_data).execute()
    except Exception as e:
        print(f"ОШИБКА БАЗЫ: {e}")
        return bot.reply_to(message, f"❌ Ошибка базы данных: {e}")
    
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("✅ Да", callback_data=f"v_yes_{guest_id}"))
    markup.add(types.InlineKeyboardButton("💡 Да, аргумент на улучшение", callback_data=f"v_yes_arg_{guest_id}"))
    markup.add(types.InlineKeyboardButton("❌ Нет, аргумент против", callback_data=f"v_no_arg_{guest_id}"))
    
    text = (f"🏠 *Голосование за впис:* {username}\n"
            f"Куратор: [{message.from_user.first_name}](tg://user?id={message.from_user.id})\n"
            f"Срок: {'Бессрочно' if is_permanent else f'{days} дн.'}\n\n"
            f"⏳ Таймер: 3 часа.")
            
    try:
        msg = bot.send_message(message.chat.id, text, parse_mode='Markdown', reply_markup=markup)
        supabase.table('commune_guests').update({'message_id': msg.message_id}).eq('id', guest_id).execute()
    except Exception as e:
        print(f"ОШИБКА ОТПРАВКИ: {e}")
        return bot.reply_to(message, f"❌ Ошибка при отправке сообщения: {e}")
    
    # Таймер на 3 часа (10800 секунд)
    threading.Timer(10800, process_vote_result, args=[guest_id, message.chat.id, days]).start()

@bot.callback_query_handler(func=lambda call: call.data.startswith('v_'))
def handle_guest_vote(call):
    bot.answer_callback_query(call.id)
    parts = call.data.split('_')
    vote_type = parts[1]
    guest_id = parts[2]
    
    if vote_type == 'yes':
        bot.send_message(call.message.chat.id, f"✅ {call.from_user.first_name} проголосовал ЗА.")
    elif vote_type == 'yes_arg':
        msg = bot.send_message(call.message.chat.id, f"💡 {call.from_user.first_name}, напиши свой аргумент на улучшение (следующим сообщением):")
        bot.register_next_step_handler(msg, save_pro_argument, guest_id)
    elif vote_type == 'no_arg':
        msg = bot.send_message(call.message.chat.id, f"❌ {call.from_user.first_name}, напиши аргумент ПРОТИВ (следующим сообщением):")
        bot.register_next_step_handler(msg, save_contra_argument, guest_id, call.message.chat.id)

def save_pro_argument(message, guest_id):
    supabase.table('commune_guests').update({'pro_argument': message.text}).eq('id', guest_id).execute()
    bot.send_message(message.chat.id, "Аргумент 'За' сохранен.")

def save_contra_argument(message, guest_id, chat_id):
    supabase.table('commune_guests').update({'contra_argument': message.text, 'status': 'rejected'}).eq('id', guest_id).execute()
    bot.send_message(message.chat.id, "❌ Аргумент 'Против' сохранен. Гость отклонен.")
    
    guest_data = supabase.table('commune_guests').select('message_id').eq('id', guest_id).execute().data[0]
    if guest_data and guest_data.get('message_id'):
        try: 
            bot.edit_message_text("❌ Голосование отменено. Поступил аргумент против.", chat_id, guest_data['message_id'])
        except: pass

def process_vote_result(guest_id, chat_id, days):
    res = supabase.table('commune_guests').select('*').eq('id', guest_id).execute()
    if not res.data: return
    guest = res.data[0]
    
    if guest['status'] != 'voting': return 
    
    now = datetime.now(timezone.utc)
    end_date = None if guest['is_permanent'] else (now + timedelta(days=days)).isoformat()
    
    supabase.table('commune_guests').update({
        'status': 'active',
        'start_date': now.isoformat(),
        'end_date': end_date
    }).eq('id', guest_id).execute()
    
    text = f"✅ *Голосование завершено!*\nГость {guest['username']} принят на {'бессрочно' if guest['is_permanent'] else f'{days} дн.'}"
    bot.send_message(chat_id, text, parse_mode='Markdown')
    if guest.get('message_id'):
        try: bot.edit_message_text(text, chat_id, guest['message_id'], parse_mode='Markdown')
        except: pass

# Фоновый поток для напоминаний
def check_guest_expirations():
    while True:
        try:
            now = datetime.now(timezone.utc)
            warning_date = (now + timedelta(days=2)).isoformat()
            res = supabase.table('commune_guests').select('*').eq('status', 'active').eq('is_permanent', False).lte('end_date', warning_date).gte('end_date', now.isoformat()).execute()
            
            for guest in res.data:
                try:
                    bot.send_message(MASTER_TG_ID, f"⚠️ У гостя {guest['username']} впис заканчивается {guest['end_date'][:10]}! Продлить или выселить?")
                except: pass
        except Exception as e:
            print(f"Error in reminder thread: {e}")
        time.sleep(86400) # Проверка раз в сутки

threading.Thread(target=check_guest_expirations, daemon=True).start()

# --- ЗАДАЧИ В ЧАТЕ СООБЩЕСТВА ---

def get_community_by_chat(chat_id):
    res = supabase.table('communities').select('*').eq('telegram_chat_id', chat_id).execute()
    return res.data[0] if res.data else None

@bot.message_handler(commands=['bind'])
def bind_community(message):
    # Только админ или лидер может привязать чат
    # (Для простоты проверяем только MASTER_TG_ID, но можно расширить)
    if message.from_user.id != MASTER_TG_ID:
        return bot.reply_to(message, "⛔ Только Мастер может привязать чат к сообществу.")
    
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        return bot.reply_to(message, "Использование: `/bind Название сообщества`\nПример: `/bind Бестиарий`")
    
    comm_name = args[1]
    res = supabase.table('communities').select('id, name').eq('name', comm_name).execute()
    if not res.data:
        return bot.reply_to(message, f"❌ Сообщество '{comm_name}' не найдено.")
    
    comm_id = res.data[0]['id']
    supabase.table('communities').update({'telegram_chat_id': message.chat.id}).eq('id', comm_id).execute()
    bot.reply_to(message, f"✅ Этот чат успешно привязан к сообществу *{comm_name}*!\nТеперь пиши /tasks чтобы увидеть задачи.", parse_mode='Markdown')

@bot.message_handler(commands=['tasks', 'задачи'])
def show_tasks(message):
    try:
        bot.reply_to(message, "🔍 Ищу задачи для этого чата...")
        
        comm = get_community_by_chat(message.chat.id)
        if not comm:
            return bot.reply_to(message, "⚠️ Этот чат не привязан к сообществу. Напиши `/bind Название`.")
            
        # ИСПРАВЛЕНО: 'null' в кавычках
        res = supabase.table('tasks').select('id, title, status').eq('community_id', comm['id']).is_('deleted_at', 'null').execute()
        if not res.data:
            return bot.reply_to(message, "В этом сообществе пока нет задач.")
            
        markup = types.InlineKeyboardMarkup()
        for t in res.data:
            status = t.get('status', 'open')
            icon = '🟢' if status == 'open' else ('🟡' if status == 'in_progress' else '✅')
            markup.add(types.InlineKeyboardButton(f"{icon} {t['title']}", callback_data=f"t_view:{t['id']}"))
            
        bot.reply_to(message, f"📋 <b>Задачи сообщества {comm['name']}</b>:", parse_mode='HTML', reply_markup=markup)
    except Exception as e:
        bot.reply_to(message, f"💥 Ошибка при поиске задач: {str(e)}")

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_status:'))
def change_status_menu(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    
    task = supabase.table('tasks').select('community_id').eq('id', task_id).execute().data[0]
    comm = supabase.table('communities').select('board_columns').eq('id', task['community_id']).execute().data[0]
    cols = comm.get('board_columns') or ['open', 'in_progress', 'review', 'completed']
    
    markup = types.InlineKeyboardMarkup()
    for col in cols:
        label = {'open': 'Открыта', 'in_progress': 'В работе', 'review': 'На проверке', 'completed': 'Завершена'}.get(col, col)
        markup.add(types.InlineKeyboardButton(label, callback_data=f"t_setstatus:{task_id}:{col}"))
        
    markup.add(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"t_view:{task_id}"))
    bot.edit_message_text("Выбери новый статус:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_setstatus:'))
def change_status_do(call):
    bot.answer_callback_query(call.id)
    parts = call.data.split(':')
    task_id, new_status = parts[1], parts[2]
    
    supabase.table('tasks').update({'status': new_status, 'board_column': new_status}).eq('id', task_id).execute()
    call.data = f"t_view:{task_id}"
    view_task_chat(call)
        
@bot.callback_query_handler(func=lambda call: call.data == 't_back')
def back_to_tasks(call):
    bot.answer_callback_query(call.id)
    show_tasks(call.message)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_take:'))
def take_task_chat(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    
    # Получаем user_id по telegram_id
    u_res = supabase.table('users').select('id').eq('telegram_id', call.from_user.id).execute()
    if not u_res.data:
        return bot.answer_callback_query(call.id, "Ошибка: ты не зарегистрирован на портале. Зайди через Mini App.", show_alert=True)
    user_id = u_res.data[0]['id']
    
    supabase.table('task_assignees').upsert({'task_id': task_id, 'user_id': user_id, 'status': 'in_progress'}, on_conflict='task_id,user_id').execute()
    supabase.table('tasks').update({'status': 'in_progress'}).eq('id', task_id).execute()
    
    view_task_chat(call)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_submit:'))
def submit_task_chat(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    
    u_res = supabase.table('users').select('id').eq('telegram_id', call.from_user.id).execute()
    user_id = u_res.data[0]['id'] if u_res.data else None
    
    supabase.table('tasks').update({'status': 'review', 'completed_by_id': user_id}).eq('id', task_id).execute()
    view_task_chat(call)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_check:'))
def show_checklist_chat(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    
    # ИСПРАВЛЕНО: 'null' в кавычках
    res = supabase.table('checklist_items').select('*').eq('task_id', task_id).is_('deleted_at', 'null').order('order_index').execute()
    
    markup = types.InlineKeyboardMarkup()
    for item in res.data:
        icon = "✅" if item['is_completed'] else "⬜️"
        markup.add(types.InlineKeyboardButton(f"{icon} {item['text']}", callback_data=f"chk:{item['id']}"))
        
    markup.add(types.InlineKeyboardButton("⬅️ Назад к задаче", callback_data=f"t_view:{task_id}"))
    bot.edit_message_text("📝 <b>Чек-лист:</b>", call.message.chat.id, call.message.message_id, parse_mode='HTML', reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('chk:'))
def toggle_checklist_chat(call):
    bot.answer_callback_query(call.id)
    item_id = call.data.split(':')[1]
    
    # Получаем текущий статус
    res = supabase.table('checklist_items').select('is_completed').eq('id', item_id).execute()
    if res.data:
        new_status = not res.data[0]['is_completed']
        supabase.table('checklist_items').update({'is_completed': new_status}).eq('id', item_id).execute()
    
    # Обновляем сообщение
    show_checklist_chat(call)

# --- СИСТЕМА ЗАДАЧ В БОТЕ (ПОЛНАЯ ВЕРСИЯ) ---

# Словарь для хранения списков исполнителей (чтобы не ломать лимит кнопок)
temp_assign_lists = {}

def get_mention(name, tg_id):
    if not tg_id: return name
    return f"<a href='tg://user?id={tg_id}'>{name}</a>"

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_view:'))
def view_task_chat(call):
    bot.answer_callback_query(call.id)
    try:
        task_id = call.data.split(':')[1]
        
        res = supabase.table('tasks').select('*, task_assignees(*, users(name, telegram_id))').eq('id', task_id).execute()
        if not res.data: 
            return bot.send_message(call.message.chat.id, "Задача не найдена.")
        task = res.data[0]
        
        assignees_list = []
        for a in task.get('task_assignees', []):
            if a.get('users'):
                assignees_list.append(get_mention(a['users']['name'], a['users'].get('telegram_id')))
        assignees = ", ".join(assignees_list) if assignees_list else "Нет"
        
        comm_res = supabase.table('communities').select('board_columns').eq('id', task['community_id']).execute()
        cols = ['open', 'in_progress', 'review', 'completed']
        if comm_res.data and comm_res.data[0].get('board_columns'):
            cols = comm_res.data[0]['board_columns']
            
        status_ru = {'open': 'Открыта', 'in_progress': 'В работе', 'review': 'На проверке', 'completed': 'Завершена'}.get(task.get('status', ''), task.get('status', 'Неизвестно'))
        
        text = f"📌 <b>{task['title']}</b>\n"
        text += f"Статус: {status_ru}\n"
        text += f"Баллы: {task.get('points', 0)}\n"
        text += f"Исполнители: {assignees}\n\n"
        if task.get('description'):
            text += f"<i>{task['description']}</i>"
            
        markup = types.InlineKeyboardMarkup()
        
        if task.get('status') == 'open':
            markup.add(types.InlineKeyboardButton("✋ Взять в работу", callback_data=f"t_take:{task_id}"))
        elif task.get('status') == 'in_progress':
            markup.add(types.InlineKeyboardButton("📤 На проверку", callback_data=f"t_submit:{task_id}"))
        elif task.get('status') == 'review':
            markup.add(types.InlineKeyboardButton("✅ Принять", callback_data=f"t_accept:{task_id}"))
            markup.add(types.InlineKeyboardButton("❌ Вернуть в работу", callback_data=f"t_reject:{task_id}"))

        markup.add(types.InlineKeyboardButton("🔄 Изменить статус", callback_data=f"t_status:{task_id}"))

        row2 = []
        checklist = supabase.table('checklist_items').select('id').eq('task_id', task_id).is_('deleted_at', 'null').execute()
        if checklist.data:
            row2.append(types.InlineKeyboardButton("📝 Чек-лист", callback_data=f"t_check:{task_id}"))
        row2.append(types.InlineKeyboardButton("👥 Назначить", callback_data=f"t_assign:{task_id}"))
        markup.row(*row2)
            
        markup.add(types.InlineKeyboardButton("⬅️ Назад к задачам", callback_data="t_back"))
        
        bot.edit_message_text(text, call.message.chat.id, call.message.message_id, parse_mode='HTML', reply_markup=markup)
    except Exception as e:
        bot.send_message(call.message.chat.id, f"💥 Ошибка: {str(e)}")

@bot.callback_query_handler(func=lambda call: call.data == 't_back')
def back_to_tasks(call):
    bot.answer_callback_query(call.id)
    show_tasks(call.message)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_take:'))
def take_task_chat(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    u_res = supabase.table('users').select('id').eq('telegram_id', call.from_user.id).execute()
    if not u_res.data:
        return bot.answer_callback_query(call.id, "Ошибка: ты не зарегистрирован. Зайди на сайт.", show_alert=True)
    user_id = u_res.data[0]['id']
    
    supabase.table('task_assignees').upsert({'task_id': task_id, 'user_id': user_id, 'status': 'in_progress'}, on_conflict='task_id,user_id').execute()
    supabase.table('tasks').update({'status': 'in_progress'}).eq('id', task_id).execute()
    call.data = f"t_view:{task_id}"
    view_task_chat(call)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_submit:'))
def submit_task_chat(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    u_res = supabase.table('users').select('id').eq('telegram_id', call.from_user.id).execute()
    user_id = u_res.data[0]['id'] if u_res.data else None
    supabase.table('tasks').update({'status': 'review', 'completed_by_id': user_id}).eq('id', task_id).execute()
    call.data = f"t_view:{task_id}"
    view_task_chat(call)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_reject:'))
def reject_task_chat(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    supabase.table('tasks').update({'status': 'in_progress', 'completed_by_id': None}).eq('id', task_id).execute()
    call.data = f"t_view:{task_id}"
    view_task_chat(call)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_status:'))
def change_status_menu(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    task = supabase.table('tasks').select('community_id').eq('id', task_id).execute().data[0]
    comm = supabase.table('communities').select('board_columns').eq('id', task['community_id']).execute().data[0]
    cols = comm.get('board_columns') or ['open', 'in_progress', 'review', 'completed']
    
    markup = types.InlineKeyboardMarkup()
    for col in cols:
        label = {'open': 'Открыта', 'in_progress': 'В работе', 'review': 'На проверке', 'completed': 'Завершена'}.get(col, col)
        markup.add(types.InlineKeyboardButton(label, callback_data=f"t_setstatus:{task_id}:{col}"))
    markup.add(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"t_view:{task_id}"))
    bot.edit_message_text("Выбери новый статус:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_setstatus:'))
def change_status_do(call):
    bot.answer_callback_query(call.id)
    parts = call.data.split(':')
    task_id, new_status = parts[1], parts[2]
    supabase.table('tasks').update({'status': new_status, 'board_column': new_status}).eq('id', task_id).execute()
    call.data = f"t_view:{task_id}"
    view_task_chat(call)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_assign:'))
def assign_task_menu(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    t_res = supabase.table('tasks').select('community_id').eq('id', task_id).execute()
    comm_id = t_res.data[0]['community_id']
    members = supabase.table('memberships').select('user_id, users(name)').eq('community_id', comm_id).is_('deleted_at', 'null').execute()
    
    if not members.data:
        return bot.send_message(call.message.chat.id, "В сообществе нет участников.")
        
    markup = types.InlineKeyboardMarkup()
    temp_assign_lists[task_id] = []
    for idx, m in enumerate(members.data):
        if m.get('users'):
            temp_assign_lists[task_id].append(m['user_id'])
            markup.add(types.InlineKeyboardButton(m['users']['name'], callback_data=f"t_doassign:{task_id}:{idx}"))
    markup.add(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"t_view:{task_id}"))
    bot.edit_message_text("Кого назначить исполнителем?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_doassign:'))
def assign_task_do(call):
    bot.answer_callback_query(call.id)
    parts = call.data.split(':')
    task_id, idx = parts[1], int(parts[2])
    user_list = temp_assign_lists.get(task_id, [])
    
    if idx >= len(user_list):
        return bot.answer_callback_query(call.id, "Ошибка: список устарел.", show_alert=True)
    user_id = user_list[idx]
    
    try:
        supabase.table('task_assignees').upsert({'task_id': task_id, 'user_id': user_id, 'status': 'in_progress'}, on_conflict='task_id,user_id').execute()
        supabase.table('tasks').update({'status': 'in_progress'}).eq('id', task_id).execute()
        
        u_info = supabase.table('users').select('name, telegram_id').eq('id', user_id).execute().data[0]
        mention = get_mention(u_info['name'], u_info['telegram_id'])
        bot.send_message(call.message.chat.id, f"👤 Задача назначена на {mention}", parse_mode='HTML')
    except Exception as e:
        bot.send_message(call.message.chat.id, f"Ошибка: {e}")
        
    call.data = f"t_view:{task_id}"
    view_task_chat(call)

class DummyHandler(BaseHTTPRequestHandler):
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b"Bot is alive")
    def do_HEAD(self): self.send_response(200); self.end_headers()

@bot.message_handler(commands=['newtask'])
def create_task_chat(message):
    comm = get_community_by_chat(message.chat.id)
    if not comm:
        return bot.reply_to(message, "⚠️ Этот чат не привязан к сообществу. Напиши `/bind Название`.")
        
    # Проверяем, является ли человек лидером или админом
    # (Для простоты проверяем MASTER_TG_ID и тех, у кого есть членство с ролью leader в этом сообществе)
    u_res = supabase.table('users').select('id').eq('telegram_id', message.from_user.id).execute()
    if not u_res.data:
        return bot.reply_to(message, "⛔ Тебя нет в базе. Зайди на портал.")
    user_id = u_res.data[0]['id']
    
    if message.from_user.id != MASTER_TG_ID:
        role_res = supabase.table('memberships').select('role').eq('user_id', user_id).eq('community_id', comm['id']).execute()
        if not role_res.data or not role_res.data[0]['role'].startswith('leader'):
            return bot.reply_to(message, "⛔ Только лидер сообщества или Мастер могут создавать задачи.")

    # Парсим текст: /newtask Название | Описание | Баллы
    try:
        args = message.text.replace('/newtask', '').split('|')
        title = args[0].strip()
        if not title: raise ValueError
        description = args[1].strip() if len(args) > 1 else ""
        points = int(args[2].strip()) if len(args) > 2 else 1
    except:
        return bot.reply_to(message, "⚠️ Формат: `/newtask Название | Описание | Баллы`\nПример: `/newtask Полить цветы | В кабинете | 3`", parse_mode='Markdown')

    task_id = str(uuid.uuid4())
    task_data = {
        'id': task_id,
        'community_id': comm['id'],
        'title': title,
        'description': description,
        'points': points,
        'creator_id': user_id,
        'status': 'open'
    }
    
    try:
        supabase.table('tasks').insert(task_data).execute()
        bot.reply_to(message, f"✅ <b>Задача создана!</b>\n\n📌 {title}\n📝 {description or 'Без описания'}\n⭐️ Баллы: {points}", parse_mode='HTML')
    except Exception as e:
        bot.reply_to(message, f"💥 Ошибка при создании: {str(e)}")

# --- НАЗНАЧЕНИЕ ОТВЕТСТВЕННОГО ---
@bot.callback_query_handler(func=lambda call: call.data.startswith('t_assign:'))
def assign_task_menu(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    
    t_res = supabase.table('tasks').select('community_id').eq('id', task_id).execute()
    comm_id = t_res.data[0]['community_id']
    
    members = supabase.table('memberships').select('user_id, users(name)').eq('community_id', comm_id).is_('deleted_at', 'null').execute()
    if not members.data:
        return bot.send_message(call.message.chat.id, "В сообществе нет участников.")
        
    markup = types.InlineKeyboardMarkup()
    temp_assign_lists[task_id] = []
    
    for idx, m in enumerate(members.data):
        if m.get('users'):
            temp_assign_lists[task_id].append(m['user_id'])
            markup.add(types.InlineKeyboardButton(m['users']['name'], callback_data=f"t_doassign:{task_id}:{idx}"))
            
    markup.add(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"t_view:{task_id}"))
    bot.edit_message_text("Кого назначить исполнителем?", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('t_doassign:'))
def assign_task_do(call):
    bot.answer_callback_query(call.id)
    parts = call.data.split(':')
    task_id, idx = parts[1], int(parts[2])
    
    user_list = temp_assign_lists.get(task_id, [])
    if idx >= len(user_list):
        return bot.answer_callback_query(call.id, "Ошибка: список устарел, откройте задачу заново.", show_alert=True)
    
    user_id = user_list[idx]
    
    try:
        supabase.table('task_assignees').upsert({'task_id': task_id, 'user_id': user_id, 'status': 'in_progress'}, on_conflict='task_id,user_id').execute()
        supabase.table('tasks').update({'status': 'in_progress'}).eq('id', task_id).execute()
        
        # Получаем данные назначенного для тега
        u_info = supabase.table('users').select('name, telegram_id').eq('id', user_id).execute().data[0]
        mention = get_mention(u_info['name'], u_info['telegram_id'])
        
        # Отправляем сообщение в чат с тегом
        bot.send_message(call.message.chat.id, f"👤 Задача назначена на {mention}", parse_mode='HTML')
        
    except Exception as e:
        bot.send_message(call.message.chat.id, f"Ошибка: {e}")
        
    call.data = f"t_view:{task_id}"
    view_task_chat(call)
    
# --- ОТКЛОНЕНИЕ ЗАДАЧИ ---
@bot.callback_query_handler(func=lambda call: call.data.startswith('t_reject:'))
def reject_task_chat(call):
    bot.answer_callback_query(call.id)
    task_id = call.data.split(':')[1]
    supabase.table('tasks').update({'status': 'in_progress', 'completed_by_id': None}).eq('id', task_id).execute()
    bot.answer_callback_query(call.id, "Задача возвращена в работу!", show_alert=True)
    call.data = f"t_view:{task_id}"
    view_task_chat(call)

def run_server():
    port = int(os.environ.get("PORT", 8080))
    HTTPServer(('0.0.0.0', port), DummyHandler).serve_forever()

threading.Thread(target=run_server, daemon=True).start()

# --- ЗАПУСК С ЗАЩИТОЙ ОТ ПАДЕНИЙ ---
print("Бот запущен...")
while True:
    try:
        bot.remove_webhook()
        bot.infinity_polling(timeout=10, long_polling_timeout=5)
    except Exception as e:
        print(f"Критическая ошибка сети: {e}. Перезапуск через 5 секунд...")
        time.sleep(5)
