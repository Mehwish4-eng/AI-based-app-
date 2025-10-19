from fastapi import FastAPI, APIRouter, HTTPException, Cookie, Response
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Optional
import uuid
from datetime import datetime, timezone, timedelta
import httpx
import base64
from emergentintegrations.llm.chat import LlmChat, UserMessage
from emergentintegrations.llm.openai.image_generation import OpenAIImageGeneration

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Create the main app
app = FastAPI()
api_router = APIRouter(prefix="/api")

# Models
class User(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    email: str
    name: str
    picture: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class UserSession(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    session_token: str
    expires_at: datetime
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class SessionRequest(BaseModel):
    session_id: str

class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    conversation_id: str
    role: str  # user or assistant
    content: str
    message_type: str = "text"  # text or image
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class Conversation(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    category: str  # homework, email, topic
    title: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ChatRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None
    category: str  # homework, email, topic

class ImageRequest(BaseModel):
    prompt: str

# Auth helper
async def get_current_user(session_token: Optional[str] = None) -> Optional[User]:
    if not session_token:
        return None
    
    session_doc = await db.user_sessions.find_one(
        {"session_token": session_token}
    )
    
    if not session_doc:
        return None
    
    # Check if session expired
    if isinstance(session_doc['expires_at'], str):
        expires_at = datetime.fromisoformat(session_doc['expires_at'])
    else:
        expires_at = session_doc['expires_at']
    
    if expires_at < datetime.now(timezone.utc):
        return None
    
    user_doc = await db.users.find_one({"id": session_doc["user_id"]}, {"_id": 0})
    if not user_doc:
        return None
    
    if isinstance(user_doc.get('created_at'), str):
        user_doc['created_at'] = datetime.fromisoformat(user_doc['created_at'])
    
    return User(**user_doc)

# Auth endpoints
@api_router.post("/auth/session")
async def create_session(request: SessionRequest, response: Response):
    try:
        # Call Emergent auth service
        async with httpx.AsyncClient() as client:
            auth_response = await client.get(
                "https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data",
                headers={"X-Session-ID": request.session_id}
            )
            
            if auth_response.status_code != 200:
                raise HTTPException(status_code=401, detail="Invalid session ID")
            
            auth_data = auth_response.json()
        
        # Check if user exists
        existing_user = await db.users.find_one({"email": auth_data["email"]}, {"_id": 0})
        
        if existing_user:
            user = User(**existing_user)
        else:
            # Create new user
            user = User(
                email=auth_data["email"],
                name=auth_data["name"],
                picture=auth_data.get("picture")
            )
            user_dict = user.model_dump()
            user_dict['created_at'] = user_dict['created_at'].isoformat()
            await db.users.insert_one(user_dict)
        
        # Create session
        session_token = auth_data["session_token"]
        expires_at = datetime.now(timezone.utc) + timedelta(days=7)
        
        session = UserSession(
            user_id=user.id,
            session_token=session_token,
            expires_at=expires_at
        )
        
        session_dict = session.model_dump()
        session_dict['expires_at'] = session_dict['expires_at'].isoformat()
        session_dict['created_at'] = session_dict['created_at'].isoformat()
        
        await db.user_sessions.insert_one(session_dict)
        
        # Set httpOnly cookie
        response.set_cookie(
            key="session_token",
            value=session_token,
            httponly=True,
            secure=True,
            samesite="none",
            path="/",
            max_age=7 * 24 * 60 * 60
        )
        
        return {"user": user.model_dump(), "session_token": session_token}
    
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Session creation error: {str(e)}")
        raise HTTPException(status_code=401, detail="Invalid session or authentication failed")

@api_router.get("/auth/me")
async def get_me(
    session_token: Optional[str] = Cookie(None),
    authorization: Optional[str] = None
):
    # Try cookie first, then Authorization header
    token = session_token
    if not token and authorization:
        token = authorization.replace("Bearer ", "")
    
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    user = await get_current_user(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid session")
    
    return user

@api_router.post("/auth/logout")
async def logout(
    response: Response,
    session_token: Optional[str] = Cookie(None)
):
    if session_token:
        await db.user_sessions.delete_one({"session_token": session_token})
    
    response.delete_cookie(
        key="session_token",
        path="/",
        secure=True,
        samesite="none"
    )
    
    return {"message": "Logged out successfully"}

# Conversation endpoints
@api_router.get("/conversations")
async def get_conversations(
    session_token: Optional[str] = Cookie(None),
    authorization: Optional[str] = None
):
    token = session_token or (authorization.replace("Bearer ", "") if authorization else None)
    user = await get_current_user(token)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    conversations = await db.conversations.find(
        {"user_id": user.id},
        {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    
    for conv in conversations:
        if isinstance(conv.get('created_at'), str):
            conv['created_at'] = datetime.fromisoformat(conv['created_at'])
    
    return conversations

@api_router.get("/conversations/{conversation_id}/messages")
async def get_messages(
    conversation_id: str,
    session_token: Optional[str] = Cookie(None),
    authorization: Optional[str] = None
):
    token = session_token or (authorization.replace("Bearer ", "") if authorization else None)
    user = await get_current_user(token)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    # Verify conversation belongs to user
    conversation = await db.conversations.find_one(
        {"id": conversation_id, "user_id": user.id},
        {"_id": 0}
    )
    
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    
    messages = await db.messages.find(
        {"conversation_id": conversation_id},
        {"_id": 0}
    ).sort("created_at", 1).to_list(1000)
    
    for msg in messages:
        if isinstance(msg.get('created_at'), str):
            msg['created_at'] = datetime.fromisoformat(msg['created_at'])
    
    return messages

# Chat endpoint
@api_router.post("/chat")
async def chat(
    request: ChatRequest,
    session_token: Optional[str] = Cookie(None),
    authorization: Optional[str] = None
):
    token = session_token or (authorization.replace("Bearer ", "") if authorization else None)
    user = await get_current_user(token)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    try:
        # Check if it's image generation request
        is_image_request = any(keyword in request.message.lower() for keyword in [
            'image', 'picture', 'photo', 'draw', 'generate', 'create image',
            'show me', 'make me', 'design'
        ])
        
        # Create or get conversation
        if request.conversation_id:
            conversation = await db.conversations.find_one(
                {"id": request.conversation_id},
                {"_id": 0}
            )
            if not conversation:
                raise HTTPException(status_code=404, detail="Conversation not found")
        else:
            # Create new conversation
            conversation = Conversation(
                user_id=user.id,
                category=request.category,
                title=request.message[:50] + "..." if len(request.message) > 50 else request.message
            )
            conv_dict = conversation.model_dump()
            conv_dict['created_at'] = conv_dict['created_at'].isoformat()
            await db.conversations.insert_one(conv_dict)
        
        conversation_id = conversation["id"] if isinstance(conversation, dict) else conversation.id
        
        # Save user message
        user_message = ChatMessage(
            conversation_id=conversation_id,
            role="user",
            content=request.message,
            message_type="text"
        )
        user_msg_dict = user_message.model_dump()
        user_msg_dict['created_at'] = user_msg_dict['created_at'].isoformat()
        await db.messages.insert_one(user_msg_dict)
        
        # Generate response
        if is_image_request:
            # Generate image
            image_gen = OpenAIImageGeneration(
                api_key=os.environ.get('EMERGENT_LLM_KEY')
            )
            images = await image_gen.generate_images(
                prompt=request.message,
                model="gpt-image-1",
                number_of_images=1
            )
            
            if images and len(images) > 0:
                image_base64 = base64.b64encode(images[0]).decode('utf-8')
                response_content = f"data:image/png;base64,{image_base64}"
                message_type = "image"
            else:
                raise HTTPException(status_code=500, detail="Failed to generate image")
        else:
            # Text chat with GPT-5
            system_messages = {
                "homework": "You are a helpful homework assistant. Help students understand concepts and solve problems step by step.",
                "email": "You are a professional email writing assistant. Help users compose clear, professional emails.",
                "topic": "You are a knowledgeable tutor. Explain topics in simple, easy-to-understand language."
            }
            
            chat = LlmChat(
                api_key=os.environ.get('EMERGENT_LLM_KEY'),
                session_id=conversation_id,
                system_message=system_messages.get(request.category, "You are a helpful assistant.")
            ).with_model("openai", "gpt-5")
            
            user_msg = UserMessage(text=request.message)
            response_content = await chat.send_message(user_msg)
            message_type = "text"
        
        # Save assistant message
        assistant_message = ChatMessage(
            conversation_id=conversation_id,
            role="assistant",
            content=response_content,
            message_type=message_type
        )
        assist_msg_dict = assistant_message.model_dump()
        assist_msg_dict['created_at'] = assist_msg_dict['created_at'].isoformat()
        await db.messages.insert_one(assist_msg_dict)
        
        return {
            "conversation_id": conversation_id,
            "message": assistant_message.model_dump()
        }
    
    except Exception as e:
        logging.error(f"Chat error: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# Include router
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()