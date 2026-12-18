
import discord
import random
import os
import logging

from dotenv import load_dotenv
from discord.ext import tasks

# Logging helps diagnose Gateway connection issues
logging.basicConfig(level=logging.INFO)

# Intents
intents = discord.Intents.default()
intents.message_content = True

client = discord.Client(intents=intents)

YAMS_LIST = [
    "Frutiger",
    "Code",
    "Code Rot",
    "Code Rotted Y2K Frutiger Aero",
    "Windows Vista",
    "Pibby Glitch",
    "Non-Euclidean Horror PS1 Graphics",
    "01"
]


# --- Greeting / Command Handler ---
async def send_greeting(message):

    content = message.content.lower()

    if content.startswith("/"):

        command_type = content.split()[0]

        if command_type == "/help":
            await message.channel.send(
                "Commands available:\n"
                "* `/help` - Show commands\n"
                "* `/random` - Give a random number\n"
                "* `/yams` - Yams"
            )

        elif command_type == "/random":
            number = random.randint(1, 100)
            await message.channel.send(
                f"Your random number is {number}!"
            )

        elif command_type == "/yams":
            number = random.randint(1, 100)
            yams = get_random_yams()
            await message.channel.send(
                f"Oi hughie {yams} yams at {number} o'clock"
            )


# --- Status Task ---
@tasks.loop(seconds=60)
async def update_status():

    x = random.randint(1, 100)

    if x == 67:
        activity_text = "You are GAY"
    else:
        activity_text = str(x)

    await client.change_presence(
        activity=discord.CustomActivity(
            name=f"🟢 {activity_text}"
        )
    )


@update_status.before_loop
async def before_status():
    await client.wait_until_ready()


# --- Bot Ready Event ---
@client.event
async def on_ready():

    print(f"Bot is online: {client.user}")
    print(f"Bot ID: {client.user.id}")

    if not update_status.is_running():
        update_status.start()


# --- Message Listener ---
@client.event
async def on_message(message):

    if message.author.bot:
        return

    await send_greeting(message)


def get_random_yams():
    return random.choice(YAMS_LIST)


# --- Load Environment ---
load_dotenv()

token = os.getenv("TOKEN")

if not token:
    raise ValueError("Missing Discord bot token!")

client.run(token, log_handler=None)
