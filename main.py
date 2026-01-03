from fastapi import FastAPI, Header, HTTPException, status, Depends, Form
from supabase import create_client, Client
from pydantic import BaseModel
from fastapi import UploadFile, File
import pandas as pd
import io
from supabase_auth.errors import AuthApiError
from fastapi.middleware.cors import CORSMiddleware
import datetime
import requests
import os
import sys
from dotenv import load_dotenv

# Fix encoding for Windows console to support Arabic characters
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')

load_dotenv()

app = FastAPI()
AIRTABLE_TOKEN = os.getenv("AIRTABLE_TOKEN")
base_id = os.getenv("BASE_ID")
# Default delay value in seconds (can be overridden in .env file)
DEFAULT_DELAY = 10
table_name = "Clients response"
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class Login(BaseModel):
    email: str
    password: str


class Register(BaseModel):
    user_name: str
    email: str
    password: str


class BatchCreate(BaseModel):
    goal: str
    roadmap: str
    estimated_time_seconds: int
    start_date: str  # تاريخ البداية من المستخدم (ISO format)
    phone_numbers: list[str]  # قائمة أرقام الهاتف من المستخدم (يمكن أكثر من رقم)


class BatchUpdate(BaseModel):
    goal: str | None = None
    roadmap: str | None = None
    start_date: str | None = None  # تاريخ البداية (ISO format)
    estimated_time_seconds: int | None = None  # المدة بالثواني (لحساب end_date)
    phone_numbers: list[str] | None = None  # قائمة أرقام الهاتف الجديدة



class Data(BaseModel):
    name: str
    number: str


def normalize_number(number: str) -> str:
    """Normalize phone number for comparison (remove +, spaces, dashes, etc.)"""
    # Remove common phone number formatting
    normalized = number.replace("+", "").replace(" ", "").replace("-", "").replace("(", "").replace(")", "").strip()
    return normalized

def get_client_record_id_by_phone(phone_number: str) -> str | None:
    table = "Clients"
    url = f"https://api.airtable.com/v0/{base_id}/{table}"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}

    # الرقم لازم يكون بنفس الشكل المخزن
    phone_number = format_number_with_plus(phone_number)

    params = {
        "filterByFormula": f"{{Number}}='{phone_number}'",
        "maxRecords": 1,
    }

    response = requests.get(url, headers=headers, params=params)

    if response.status_code != 200:
        print("Error fetching client:", response.text)
        return None

    data = response.json()
    records = data.get("records", [])

    if not records:
        return None

    return records[0]["id"]


def format_number_with_plus(number: str) -> str:
    """إضافة علامة + في بداية الرقم إذا لم تكن موجودة
    - إذا الرقم فيه + يخليه كما هو
    - إذا الرقم بدون + يضيف + في البداية
    """
    number = str(number).strip()
    # إزالة أي مسافات في البداية
    number = number.lstrip()
    # إذا الرقم يبدأ بـ + نتركه كما هو، وإلا نضيف +
    if not number.startswith('+'):
        number = '+' + number
    return number

def airtable_record_exists(table: str, number: str) -> bool:
    """Return True if a record with the given Number exists in the Airtable table."""
    url = f"https://api.airtable.com/v0/{base_id}/{table}"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}
    
    # Normalize the input number for comparison
    normalized_input = normalize_number(number)
    
    print(f"\n{'='*60}")
    print(f"Checking number '{number}' (normalized: '{normalized_input}') in table '{table}'")
    print(f"{'='*60}")

    try:
        all_records = []
        offset = None
        
        # Fetch all records with pagination
        while True:
            params = {
                "maxRecords": 100,
                "fields[]": ["Number"],  # Only fetch Number field for efficiency
            }
            
            if offset:
                params["offset"] = offset

            response = requests.get(url, headers=headers, params=params)
            
            print(f"  Request Status: {response.status_code}")
            
            if response.status_code != 200:
                error_data = response.json() if response.content else {}
                error_msg = error_data.get("error", {}).get("message", "Unknown error")
                print(f"  ❌ Error: {error_msg}")
                print(f"  Full response: {response.text}")
                return False

            data = response.json()
            records = data.get("records", [])
            all_records.extend(records)
            
            print(f"  Fetched {len(records)} records (total so far: {len(all_records)})")
            
            # Check for pagination
            offset = data.get("offset")
            if not offset:
                break
        
        print(f"\n  📊 Total records in '{table}': {len(all_records)}")
        
        if len(all_records) == 0:
            print(f"  ✓ Table is empty - number does not exist")
            return False
        
        # Check each record's number (normalized) against the input
        print(f"\n  🔍 Comparing against {len(all_records)} records:")
        match_found = False
        for idx, record in enumerate(all_records, 1):
            record_number = record.get("fields", {}).get("Number", "")
            if record_number:
                normalized_record = normalize_number(str(record_number))
                match = normalized_record == normalized_input
                status = "✓ MATCH" if match else "✗"
                print(f"    [{idx}] {status} | Original: '{record_number}' | Normalized: '{normalized_record}' | ID: {record.get('id')}")
                if match:
                    match_found = True
                    print(f"\n  ⚠️  MATCH FOUND! Record ID: {record.get('id')}")
            else:
                print(f"    [{idx}] ⚠️  Record has no Number field | ID: {record.get('id')}")
        
        if not match_found:
            print(f"\n  ✓ No matching number found in '{table}'")
        
        return match_found
        
    except Exception as e:
        print(f"  ❌ Exception checking number: {str(e)}")
        import traceback
        traceback.print_exc()
        # If there's an exception, don't block the save
        return False


def get_all_client_numbers() -> set:
    """Get all normalized phone numbers from the Clients table."""
    table = "Clients"
    url = f"https://api.airtable.com/v0/{base_id}/{table}"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}
    
    existing_numbers = set()
    
    try:
        offset = None
        while True:
            params = {
                "maxRecords": 100,
                "fields[]": ["Number"],
            }
            
            if offset:
                params["offset"] = offset

            response = requests.get(url, headers=headers, params=params)
            
            if response.status_code != 200:
                break

            data = response.json()
            records = data.get("records", [])
            
            for record in records:
                number = record.get("fields", {}).get("Number", "")
                if number:
                    normalized = normalize_number(str(number))
                    existing_numbers.add(normalized)
            
            offset = data.get("offset")
            if not offset:
                break
        
        return existing_numbers
        
    except Exception as e:
        print(f"Error fetching client numbers: {str(e)}")
        return set()


def get_next_batch_number() -> int:
    """جلب آخر Batch Number من Airtable وإرجاع الرقم التالي"""
    table_name = "Batches"
    url = f"https://api.airtable.com/v0/{base_id}/{table_name}"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}
    
    try:
        # جلب جميع السجلات مع pagination
        all_batch_numbers = []
        offset = None
        
        while True:
            params = {
                "maxRecords": 100,
                "fields[]": ["Batch Number"],
                "sort": [{"field": "Batch Number", "direction": "desc"}],  # ترتيب تنازلي
            }
            
            if offset:
                params["offset"] = offset
            
            response = requests.get(url, headers=headers, params=params)
            
            if response.status_code != 200:
                print(f"Error fetching batches: {response.status_code}")
                # إذا فشل، نرجع 1 كرقم افتراضي
                return 1
            
            data = response.json()
            records = data.get("records", [])
            
            for record in records:
                batch_num = record.get("fields", {}).get("Batch Number")
                if batch_num is not None:
                    try:
                        all_batch_numbers.append(int(batch_num))
                    except (ValueError, TypeError):
                        pass
            
            offset = data.get("offset")
            if not offset:
                break
        
        if len(all_batch_numbers) == 0:
            # لا توجد batches، نبدأ من 1
            return 1
        
        # إرجاع أكبر رقم + 1
        max_batch_number = max(all_batch_numbers)
        return max_batch_number + 1
        
    except Exception as e:
        print(f"Error getting next batch number: {str(e)}")
        # في حالة الخطأ، نرجع 1
        return 1


def get_batch_record_id_by_batch_number(batch_number: int | str) -> str | None:
    """Get record ID from Batches table using Batch Number"""
    table_name = "Batches"
    url = f"https://api.airtable.com/v0/{base_id}/{table_name}"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}
    
    try:
        batch_num = int(batch_number)
    except (ValueError, TypeError):
        return None
    
    params = {
        "filterByFormula": f"{{Batch Number}}={batch_num}",
        "maxRecords": 1,
    }
    
    response = requests.get(url, headers=headers, params=params)
    
    if response.status_code != 200:
        print(f"Error fetching batch by number: {response.text}")
        return None
    
    data = response.json()
    records = data.get("records", [])
    
    if not records:
        return None
    
    return records[0]["id"]


def get_linked_field_name(table_name: str) -> str | None:
    """جلب اسم حقل linked record من schema Airtable"""
    meta_url = f"https://api.airtable.com/v0/meta/bases/{base_id}/tables"
    meta_headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}
    
    try:
        response = requests.get(meta_url, headers=meta_headers)
        if response.status_code == 200:
            tables = response.json().get("tables", [])
            
            # البحث عن table ID لـ Clients
            clients_table_id = None
            for table in tables:
                if table.get("name") == "Clients":
                    clients_table_id = table.get("id")
                    break
            
            # البحث في جدول Batches عن linked record field
            for table in tables:
                if table.get("name") == table_name:
                    fields = table.get("fields", [])
                    for field in fields:
                        # البحث عن linked record field الذي يربط بجدول Clients
                        if field.get("type") == "multipleRecordLinks":
                            options = field.get("options", {})
                            linked_table_id = options.get("linkedTableId")
                            
                            # إذا وجدنا linked record يربط بجدول Clients
                            if clients_table_id and linked_table_id == clients_table_id:
                                return field.get("name")
                            
                            # أو إذا كان اسم الحقل يحتوي على "client"
                            if "client" in field.get("name", "").lower():
                                return field.get("name")
                    
                    # إذا لم نجد، نرجع أول linked record field
                    for field in fields:
                        if field.get("type") == "multipleRecordLinks":
                            return field.get("name")
    except Exception as e:
        print(f"Error fetching schema: {e}")
    
    return None


def verify_token(auth: str = Header(None)):
    if not auth:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )

    try:
        token = auth.split(" ")[1]
    except IndexError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format",
        )

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Token not found"
        )

    try:
        user = supabase.auth.get_user(token)
        if not user or not user.user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
            )
        print("user_id:", user.user.id)
        return user.user

    except AuthApiError as e:
        # Handle expired or invalid tokens
        if "expired" in str(e).lower():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired"
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
        )


url = "https://cxgobpjmqvjqtwbigkcf.supabase.co"
key = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImN4Z29icGptcXZqcXR3Ymlna2NmIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImlhdCI6MTc2NDgyMDI2OCwiZXhwIjoyMDgwMzk2MjY4fQ.XyuuJNtoothfyJcnrL3o1Giv4SSFtdQPuDvCR61FiCc"
supabase: Client = create_client(url, key)


@app.post("/login")
def login(user: Login):
    try:
        response = supabase.auth.sign_in_with_password(
            {"email": user.email, "password": user.password}
        )

        # Check for error using the attribute
        if response.user is None:
            # Usually response.message has the error info
            return {"error": response.message or "Invalid login"}

        # Access user and session as attributes
        return {"user": response.user, "session": response.session}

    except Exception as e:
        return {"error": str(e)}


# التسجيل
@app.post("/register")
def register(user: Register):
    try:
        response = supabase.auth.sign_up(
            {
                "email": user.email,
                "password": user.password,
                "options": {"data": {"DisplayName": user.user_name}},
            }
        )

        # Check for error using the attribute
        if response.user is None:
            # Usually response.message has the error info
            error_msg = response.message or "Registration failed"
            print("Register error:", error_msg)
            raise HTTPException(status_code=400, detail=error_msg)

        # Access user and session as attributes
        print("Register success:", response)
        return {"user": response.user, "session": response.session}

    except HTTPException:
        raise
    except Exception as e:
        print("Register exception:", str(e))
        raise HTTPException(status_code=400, detail=str(e))


class AirtableQuery(BaseModel):
    pageSize: int | None = None
    maxRecords: int | None = None
    offset: str | None = None
    view: str | None = None
    filterByFormula: str | None = None
    cellFormat: str | None = None
    fields: list[str] | None = None
    returnFieldsByFieldId: bool | None = None


@app.post("/airtable")
def list_records():
    url = f"https://api.airtable.com/v0/{base_id}/{table_name}"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}

    # جلب جميع السجلات مع pagination للحصول على كل البيانات
    all_records = []
    offset = None
    
    # لا نحدد view أو fields حتى نجلب كل الحقول من كل السجلات
    params = {
        "maxRecords": 100,  # الحد الأقصى لكل صفحة
        "cellFormat": "string",
        "timeZone": "UTC",
        "userLocale": "en",
        # لا نحدد fields حتى نجلب كل الحقول
        # لا نحدد view حتى نجلب كل الحقول حتى لو كانت مخفية في Grid view
    }

    while True:
        if offset:
            params["offset"] = offset
        
        response = requests.get(url, headers=headers, params=params)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            error_msg = error_data.get("error", {}).get("message", "Failed to fetch records")
            print(f"Error fetching records: {error_msg}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=error_msg
            )
        
        data = response.json()
        records = data.get("records", [])
        all_records.extend(records)
        
        # التحقق من وجود المزيد من الصفحات
        offset = data.get("offset")
        if not offset:
            break
    
    # طباعة أول سجل لفحص الحقول المتاحة
    if all_records:
        first_record = all_records[0]
        fields = first_record.get("fields", {})
        print(f"\n=== First record fields ===")
        print(f"Total fields: {len(fields)}")
        for field_name, field_value in fields.items():
            print(f"  - {field_name}: {field_value}")
        print(f"===========================\n")
    
    # فلتر الـ records - بس اللي فيها Name (اختياري)
    filtered_records = [
        r for r in all_records if r.get("fields", {}).get("Name")
    ]
    
    result = {
        "records": filtered_records,
        "total": len(filtered_records)
    }
    
    print(f"Fetched {len(filtered_records)} records from Clients response table")
    return result



from fastapi import Depends

@app.post("/airtable/create_batch")
def create_batch(
    batch: BatchCreate,
    user=Depends(verify_token)
):
    table_name = "Batches"
    url = f"https://api.airtable.com/v0/{base_id}/{table_name}"

    headers = {
        "Authorization": f"Bearer {AIRTABLE_TOKEN}",
        "Content-Type": "application/json",
    }

    # ---- Parse start date ----
    try:
        start_date_str = batch.start_date.replace("Z", "+00:00")
        if "T" not in start_date_str:
            start_date_str += "T00:00:00"

        start_date = datetime.datetime.fromisoformat(start_date_str)
        if start_date.tzinfo is None:
            start_date = start_date.replace(tzinfo=datetime.timezone.utc)

    except Exception as e:
        print("Date parse error:", e)
        start_date = datetime.datetime.utcnow().replace(tzinfo=datetime.timezone.utc)

    # ---- Calculate end date ----
    end_date = start_date + datetime.timedelta(
        seconds=batch.estimated_time_seconds
    )

    # ---- جلب record IDs لجميع الأرقام (للتحقق من وجودها) ----
    client_record_ids = []
    missing_numbers = []
    
    for phone_number in batch.phone_numbers:
        client_record_id = get_client_record_id_by_phone(phone_number)
        
        if not client_record_id:
            missing_numbers.append(phone_number)
        else:
            client_record_ids.append(client_record_id)
    
    # إذا كان هناك أرقام غير موجودة، نرفع خطأ
    if missing_numbers:
        raise HTTPException(
            status_code=400,
            detail=f"Phone numbers not found in Clients table: {', '.join(missing_numbers)}"
        )
    
    # إذا لم يتم إدخال أي رقم
    if not client_record_ids:
        raise HTTPException(
            status_code=400,
            detail="At least one phone number is required"
        )
    
    print(f"Found {len(client_record_ids)} client record IDs: {client_record_ids}")

    # ---- جلب قيمة delay من .env (إعادة تحميل .env لضمان قراءة القيمة المحدثة) ----
    load_dotenv(override=True)  # إعادة تحميل .env لقراءة القيمة المحدثة
    delay_str = os.getenv("DELAY", str(DEFAULT_DELAY))
    try:
        delay_value = int(delay_str)
    except (ValueError, TypeError):
        print(f"Warning: Invalid DELAY value in .env ('{delay_str}'), using default {DEFAULT_DELAY}")
        delay_value = DEFAULT_DELAY
    
    print(f"Using delay value: {delay_value} seconds (from .env)")

    # ---- جلب schema من Airtable لمعرفة اسم حقل linked record الصحيح ----
    linked_field_name = get_linked_field_name("Batches")
    
    # إذا لم نجد من schema، جرب الأسماء الشائعة
    if not linked_field_name:
        possible_field_names = [
            "Client",
            "Clients", 
            "Phone number",
            "phone_number",
            "Phone",
            "Client ID"
        ]
    else:
        possible_field_names = [linked_field_name]
        print(f"Found linked field name from schema: '{linked_field_name}'")
    
    # جرب كل اسم حقل - إعادة بناء fields في كل محاولة (مهم!)
    for field_name in possible_field_names:
        # ✅ إعادة بناء fields في كل محاولة (ليس copy!)
        # ✅ إرسال قائمة record_ids (يمكن أكثر من رقم)
        test_body = {
            "fields": {
                "The goal of the campaign": batch.goal,
                "The roadmap of the campaign": batch.roadmap,
                "Start date": start_date.isoformat(),
                "End date": end_date.isoformat(),
                "delay": delay_value,  # ✅ قيمة delay من .env
                field_name: client_record_ids,  # ✅ قائمة record IDs (يمكن أكثر من رقم)
            }
        }
        
        print(f"Trying field name: '{field_name}' with {len(client_record_ids)} client record IDs")
        
        response = requests.post(url, json=test_body, headers=headers)
        
        print(f"Response status: {response.status_code}")
        print(f"Response text: {response.text[:200]}")
        
        if response.status_code < 400:
            # نجح!
            result = response.json()
            print(f"✅ Success with field name: '{field_name}'")
            print(f"Created record ID: {result.get('id', 'N/A')}")
            return result
        else:
            error_text = response.text
            print(f"❌ Failed with field name '{field_name}': {error_text}")
            
            # إذا كان الخطأ ليس "UNKNOWN_FIELD_NAME"، يعني الحقل موجود لكن هناك مشكلة أخرى
            if "UNKNOWN_FIELD_NAME" not in error_text:
                # الحقل موجود لكن هناك مشكلة أخرى، نرفع الخطأ
                raise HTTPException(
                    status_code=400,
                    detail=error_text
                )
    
    # إذا وصلنا هنا، كل الأسماء فشلت
    raise HTTPException(
        status_code=400,
        detail=f"Could not find correct field name for linked record. Tried: {possible_field_names}"
    )

    return response.json()


@app.post("/airtable/create_batch_with_excel")
def create_batch_with_excel(
    file: UploadFile = File(...),
    goal: str = Form(...),
    roadmap: str = Form(...),
    start_date: str = Form(...),
    estimated_time_seconds: int = Form(...),
    user=Depends(verify_token)
):
    """إنشاء كامبين جديد مع رفع ملف Excel لإضافة الأرقام
    
    المنطق:
    - إذا كان الرقم موجود في Clients: يتم إضافته للكامبين فقط (لا يتم حفظه مرة أخرى)
    - إذا كان الرقم غير موجود وغير مكرر: يتم إضافته للكامبين وإضافته كعميل جديد في Clients
    """
    # التحقق من الحقول المطلوبة وتحويل estimated_time_seconds
    try:
        estimated_time_seconds = int(estimated_time_seconds)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400,
            detail="estimated_time_seconds must be a valid integer"
        )
    
    if not goal or not roadmap or not start_date:
        raise HTTPException(
            status_code=400,
            detail="Missing required fields: goal, roadmap, start_date"
        )
    
    table_name = "Batches"
    url = f"https://api.airtable.com/v0/{base_id}/{table_name}"
    
    headers = {
        "Authorization": f"Bearer {AIRTABLE_TOKEN}",
        "Content-Type": "application/json",
    }
    
    # ---- Parse start date ----
    try:
        start_date_str = start_date.replace("Z", "+00:00")
        if "T" not in start_date_str:
            start_date_str += "T00:00:00"
        
        start_date_dt = datetime.datetime.fromisoformat(start_date_str)
        if start_date_dt.tzinfo is None:
            start_date_dt = start_date_dt.replace(tzinfo=datetime.timezone.utc)
    except Exception as e:
        print("Date parse error:", e)
        start_date_dt = datetime.datetime.utcnow().replace(tzinfo=datetime.timezone.utc)
    
    # ---- Calculate end date ----
    end_date = start_date_dt + datetime.timedelta(seconds=estimated_time_seconds)
    
    # ---- قراءة ملف Excel ----
    content = file.file.read()
    
    try:
        if file.filename.endswith(".csv"):
            df = pd.read_csv(io.BytesIO(content))
        elif file.filename.endswith((".xls", ".xlsx")):
            df = pd.read_excel(io.BytesIO(content), dtype=str)
        else:
            raise HTTPException(400, "Only CSV or Excel files are allowed")
    except Exception as e:
        raise HTTPException(400, f"Error reading file: {str(e)}")
    
    # تنظيف أسماء الأعمدة
    df.columns = [c.strip().lower() for c in df.columns]
    
    # التحقق من وجود الأعمدة المطلوبة
    if "number" not in df.columns:
        raise HTTPException(400, "File must contain 'number' column")
    
    # جلب كل الأرقام الموجودة في جدول Clients
    existing_numbers = get_all_client_numbers()
    
    # قائمة لتخزين record IDs للأرقام التي سيتم إضافتها للكامبين
    client_record_ids = []
    seen_numbers = set()  # لتجنب التكرار في الملف نفسه
    results = []  # لتتبع النتائج
    
    # معالجة كل صف في الملف
    for idx, row in df.iterrows():
        row_num = idx + 2  # +2 لأن Excel يبدأ من الصف 2
        number = row.get("number")
        name = row.get("name", "")  # الاسم اختياري
        
        # التحقق من وجود الرقم
        if pd.isna(number):
            results.append({"row": row_num, "status": "skipped", "error": "Missing number"})
            continue
        
        # تنظيف البيانات
        number = str(number).strip()
        name = str(name).strip() if not pd.isna(name) else ""
        
        # معالجة الأرقام في Excel
        try:
            if isinstance(number, (int, float)) or (isinstance(number, str) and 'e' in number.lower()):
                num_float = float(number)
                number = str(int(num_float))
            if '.' in number and not number.startswith('+'):
                number = number.split('.')[0]
        except (ValueError, TypeError):
            pass
        
        # تطبيع الرقم للمقارنة
        normalized = normalize_number(number)
        
        # التحقق من التكرار في الملف نفسه
        if normalized in seen_numbers:
            results.append({"row": row_num, "status": "skipped", "error": "Duplicate in file", "number": number})
            continue
        
        seen_numbers.add(normalized)
        
        # التحقق من وجود الرقم في جدول Clients
        if normalized in existing_numbers:
            # الرقم موجود: نأخذ record_id ونضيفه للكامبين فقط
            client_record_id = get_client_record_id_by_phone(number)
            if client_record_id:
                client_record_ids.append(client_record_id)
                results.append({"row": row_num, "status": "added_to_campaign", "number": number, "note": "Already exists in Clients"})
            else:
                results.append({"row": row_num, "status": "error", "error": "Number exists but could not find record ID", "number": number})
        else:
            # الرقم غير موجود: نضيفه كعميل جديد ثم نضيفه للكامبين
            number_to_save = format_number_with_plus(number)
            
            # إذا لم يكن هناك اسم، نستخدم الرقم كاسم
            client_name = name if name else number_to_save
            
            try:
                # إضافة العميل الجديد إلى Airtable
                client_response = requests.post(
                    f"https://api.airtable.com/v0/{base_id}/Clients",
                    headers={
                        "Authorization": f"Bearer {AIRTABLE_TOKEN}",
                        "Content-Type": "application/json",
                    },
                    json={"fields": {"Name": client_name, "Number": number_to_save}},
                )
                
                if client_response.status_code >= 400:
                    error_data = client_response.json() if client_response.content else {}
                    error_msg = error_data.get("error", {}).get("message", "Airtable error")
                    results.append({"row": row_num, "status": "error", "error": f"Failed to add client: {error_msg}", "number": number})
                    continue
                
                # الحصول على record_id للعميل الجديد
                new_client_data = client_response.json()
                new_client_record_id = new_client_data.get("id")
                
                if new_client_record_id:
                    client_record_ids.append(new_client_record_id)
                    existing_numbers.add(normalized)  # إضافة للقائمة المحلية لتجنب التكرار
                    results.append({"row": row_num, "status": "added_as_new_client", "number": number_to_save, "name": client_name})
                else:
                    results.append({"row": row_num, "status": "error", "error": "Client added but could not get record ID", "number": number})
            except Exception as e:
                results.append({"row": row_num, "status": "error", "error": f"Error adding client: {str(e)}", "number": number})
    
    # إذا لم يتم إضافة أي رقم
    if not client_record_ids:
        raise HTTPException(
            status_code=400,
            detail="No valid phone numbers were processed from the file"
        )
    
    print(f"Processed {len(client_record_ids)} phone numbers for campaign")
    
    # ---- جلب قيمة delay من .env ----
    load_dotenv(override=True)
    delay_str = os.getenv("DELAY", str(DEFAULT_DELAY))
    try:
        delay_value = int(delay_str)
    except (ValueError, TypeError):
        delay_value = DEFAULT_DELAY
    
    # ---- جلب schema من Airtable لمعرفة اسم حقل linked record الصحيح ----
    linked_field_name = get_linked_field_name("Batches")
    
    if not linked_field_name:
        possible_field_names = [
            "Client",
            "Clients", 
            "Phone number",
            "phone_number",
            "Phone",
            "Client ID"
        ]
    else:
        possible_field_names = [linked_field_name]
        print(f"Found linked field name from schema: '{linked_field_name}'")
    
    # جرب كل اسم حقل
    for field_name in possible_field_names:
        test_body = {
            "fields": {
                "The goal of the campaign": goal,
                "The roadmap of the campaign": roadmap,
                "Start date": start_date_dt.isoformat(),
                "End date": end_date.isoformat(),
                "delay": delay_value,
                field_name: client_record_ids,
            }
        }
        
        print(f"Trying field name: '{field_name}' with {len(client_record_ids)} client record IDs")
        
        response = requests.post(url, json=test_body, headers=headers)
        
        print(f"Response status: {response.status_code}")
        print(f"Response text: {response.text[:200]}")
        
        if response.status_code < 400:
            result = response.json()
            print(f"✅ Success with field name: '{field_name}'")
            print(f"Created record ID: {result.get('id', 'N/A')}")
            
            return {
                "campaign": result,
                "summary": {
                    "total_rows": len(results),
                    "added_to_campaign_only": len([r for r in results if r["status"] == "added_to_campaign"]),
                    "added_as_new_clients": len([r for r in results if r["status"] == "added_as_new_client"]),
                    "errors": len([r for r in results if r["status"] == "error"]),
                    "skipped": len([r for r in results if r["status"] == "skipped"]),
                },
                "details": results
            }
        else:
            error_text = response.text
            print(f"❌ Failed with field name '{field_name}': {error_text}")
            
            if "UNKNOWN_FIELD_NAME" not in error_text:
                raise HTTPException(
                    status_code=400,
                    detail=error_text
                )
    
    # إذا وصلنا هنا، كل الأسماء فشلت
    raise HTTPException(
        status_code=400,
        detail=f"Could not find correct field name for linked record. Tried: {possible_field_names}"
    )

@app.post("/airtable/save_clients")
def save_clients(client: Data, user=Depends(verify_token)):
    table_name = "Clients"
    url = f"https://api.airtable.com/v0/{base_id}/{table_name}"

    headers = {
        "Authorization": f"Bearer {AIRTABLE_TOKEN}",
        "Content-Type": "application/json",
    }

    print(f"\n=== Attempting to save client ===")
    print(f"Name: {client.name}")
    print(f"Number: {client.number}")

    # Prevent duplicate numbers in Clients table only
    exists_in_clients = airtable_record_exists("Clients", client.number)
    
    print(f"Exists in Clients: {exists_in_clients}")
    
    if exists_in_clients:
        print(f"ERROR: Number {client.number} already exists in Clients table!")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Number already exists",
        )

    # إضافة + في بداية الرقم إذا لم يكن موجوداً
    number_to_save = format_number_with_plus(client.number)

    # Create a new record in Airtable
    body = {
        "fields": {
            "Name": client.name,
            "Number": number_to_save,
        }
    }

    response = requests.post(url, json=body, headers=headers)
    
    print(f"Airtable POST Status: {response.status_code}")
    
    if response.status_code >= 400:
        error_data = response.json() if response.content else {}
        error_msg = error_data.get("error", {}).get("message", "Failed to save record")
        print(f"Airtable Error: {error_msg}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to save: {error_msg}",
        )
    
    data = response.json()
    print(f"Airtable Insert Success: {data}")
    print(f"=== Save completed ===\n")

    return data


@app.post("/airtable/getclients")
def list_clients_records(query: AirtableQuery, user=Depends(verify_token)):
    table_name = "Clients"

    url = f"https://api.airtable.com/v0/{base_id}/{table_name}"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}

    # Force returning only Name and Number from Airtable API
    params = {
        "pageSize": 100,  # Maximum page size for Airtable API
        "view": "Grid view",
        "cellFormat": "string",
        "fields[]": ["Name", "Number"],  # <--- ALWAYS request these 2 fields
        "timeZone": "UTC",
        "userLocale": "en",
    }

    all_records = []
    offset = None
    
    # Fetch all records using pagination
    while True:
        if offset:
            params["offset"] = offset
        
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        
        # Make sure that only Name + Number are returned in every record
        if "records" in data:
            for record in data["records"]:
                fields = record.get("fields", {})
                record["fields"] = {
                    "Name": fields.get("Name"),
                    "Number": fields.get("Number"),
                }
            all_records.extend(data["records"])
        
        # Check if there are more pages
        if "offset" in data:
            offset = data["offset"]
        else:
            break
    
    # Return all records
    return {"records": all_records}
@app.delete("/airtable/delete_client/{record_id}")
def delete_client(record_id: str):
    table_name = "Clients"
    url = f"https://api.airtable.com/v0/{base_id}/{table_name}/{record_id}"

    headers = {
        "Authorization": f"Bearer {AIRTABLE_TOKEN}",
    }

    response = requests.delete(url, headers=headers)
    data = response.json()

    print("Airtable Delete Response:", data)

    return data


@app.post("/airtable/bulk_upload")
def bulk_upload_clients(
    file: UploadFile = File(...),
    user=Depends(verify_token),
):
    """رفع ملف CSV أو Excel وإضافة البيانات إلى جدول Clients"""
    results = []
    seen_numbers = set()

    # قراءة محتوى الملف
    content = file.file.read()

    # قراءة الملف حسب نوعه
    try:
        if file.filename.endswith(".csv"):
            df = pd.read_csv(io.BytesIO(content))
        elif file.filename.endswith((".xls", ".xlsx")):
            # قراءة Excel مع معالجة الأرقام كنص لتجنب فقدان الأصفار
            df = pd.read_excel(io.BytesIO(content), dtype=str)
        else:
            raise HTTPException(400, "Only CSV or Excel files are allowed")
    except Exception as e:
        raise HTTPException(400, f"Error reading file: {str(e)}")

    # تنظيف أسماء الأعمدة (تحويل لحروف صغيرة وإزالة المسافات)
    df.columns = [c.strip().lower() for c in df.columns]

    # التحقق من وجود الأعمدة المطلوبة
    if "name" not in df.columns or "number" not in df.columns:
        raise HTTPException(400, "File must contain 'name' and 'number' columns")

    # جلب كل الأرقام الموجودة في جدول Clients
    existing_numbers = get_all_client_numbers()

    # معالجة كل صف في الملف
    for idx, row in df.iterrows():
        row_num = idx + 2  # +2 لأن Excel يبدأ من الصف 2 (الصف 1 هو العناوين)
        name = row.get("name")
        number = row.get("number")

        # التحقق من وجود البيانات
        if pd.isna(name) or pd.isna(number):
            results.append({"row": row_num, "status": "failed", "error": "Missing name or number"})
            continue

        # تنظيف البيانات
        name = str(name).strip()
        number = str(number).strip()

        # معالجة الأرقام في Excel (إذا كانت بصيغة علمية أو رقمية)
        try:
            # إذا كان الرقم بصيغة علمية أو float، نحوله لـ int ثم string
            if isinstance(number, (int, float)) or (isinstance(number, str) and 'e' in number.lower()):
                # تحويل من صيغة علمية أو float إلى int ثم string
                num_float = float(number)
                number = str(int(num_float))
            # إزالة النقاط العشرية إذا كانت موجودة
            if '.' in number and not number.startswith('+'):
                number = number.split('.')[0]
        except (ValueError, TypeError):
            pass  # إذا فشل التحويل، نستخدم الرقم كما هو

        # تطبيع الرقم للمقارنة
        normalized = normalize_number(number)

        # التحقق من التكرار في الملف نفسه
        if normalized in seen_numbers:
            results.append({"row": row_num, "status": "failed", "error": "Duplicate in file"})
            continue

        # التحقق من وجود الرقم في جدول Clients
        if normalized in existing_numbers:
            results.append({"row": row_num, "status": "failed", "error": "Already exists in Clients"})
            continue

        seen_numbers.add(normalized)

        # إضافة + في بداية الرقم إذا لم يكن موجوداً
        number_to_save = format_number_with_plus(number)

        # إضافة الرقم إلى Airtable
        try:
            response = requests.post(
                f"https://api.airtable.com/v0/{base_id}/Clients",
                headers={
                    "Authorization": f"Bearer {AIRTABLE_TOKEN}",
                    "Content-Type": "application/json",
                },
                json={"fields": {"Name": name, "Number": number_to_save}},
            )

            if response.status_code >= 400:
                error_data = response.json() if response.content else {}
                error_msg = error_data.get("error", {}).get("message", "Airtable error")
                results.append({"row": row_num, "status": "failed", "error": error_msg})
            else:
                results.append({"row": row_num, "status": "success", "name": name, "number": number_to_save})
                existing_numbers.add(normalized)  # إضافة للقائمة المحلية لتجنب التكرار
        except Exception as e:
            results.append({"row": row_num, "status": "failed", "error": f"Error: {str(e)}"})

    return {
        "total": len(results),
        "success": len([r for r in results if r["status"] == "success"]),
        "failed": len([r for r in results if r["status"] == "failed"]),
        "details": results,
    }


def get_phone_numbers_from_record_ids(record_ids: list[str]) -> list[str]:
    """Get phone numbers from Clients table using record IDs"""
    if not record_ids:
        return []
    
    table = "Clients"
    url = f"https://api.airtable.com/v0/{base_id}/{table}"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}
    
    phone_numbers = []
    
    # Fetch records in batches (Airtable allows up to 100 records per request)
    batch_size = 100
    for i in range(0, len(record_ids), batch_size):
        batch_ids = record_ids[i:i + batch_size]
        
        # Build filterByFormula to get multiple records by ID
        # Format: OR(RECORD_ID()='recXXX', RECORD_ID()='recYYY', ...)
        if len(batch_ids) == 1:
            formula = f"RECORD_ID()='{batch_ids[0]}'"
        else:
            formula_parts = [f"RECORD_ID()='{rid}'" for rid in batch_ids]
            formula = f"OR({','.join(formula_parts)})"
        
        params = {
            "filterByFormula": formula,
            "fields[]": ["Number"],
            "maxRecords": batch_size
        }
        
        try:
            response = requests.get(url, headers=headers, params=params)
            
            if response.status_code == 200:
                data = response.json()
                records = data.get("records", [])
                for record in records:
                    number = record.get("fields", {}).get("Number", "")
                    if number:
                        phone_numbers.append(number)
            else:
                # Fallback: fetch individually if batch fails
                for record_id in batch_ids:
                    try:
                        record_url = f"{url}/{record_id}"
                        record_response = requests.get(record_url, headers=headers)
                        if record_response.status_code == 200:
                            record = record_response.json()
                            number = record.get("fields", {}).get("Number", "")
                            if number:
                                phone_numbers.append(number)
                    except Exception as e:
                        print(f"Error fetching phone number for record {record_id}: {e}")
                        continue
        except Exception as e:
            print(f"Error fetching batch of phone numbers: {e}")
            # Fallback: fetch individually
            for record_id in batch_ids:
                try:
                    record_url = f"{url}/{record_id}"
                    record_response = requests.get(record_url, headers=headers)
                    if record_response.status_code == 200:
                        record = record_response.json()
                        number = record.get("fields", {}).get("Number", "")
                        if number:
                            phone_numbers.append(number)
                except Exception as e2:
                    print(f"Error fetching phone number for record {record_id}: {e2}")
                    continue
    
    return phone_numbers


@app.get("/campaigns")
def get_campaigns(user=Depends(verify_token)):
    """Get all campaigns with their goals, roadmaps, phone numbers, start and end dates"""
    url = f"https://api.airtable.com/v0/{base_id}/Batches"
    headers = {"Authorization": f"Bearer {AIRTABLE_TOKEN}"}
    
    all_records = []
    offset = None
    
    params = {
        "maxRecords": 100,
        "cellFormat": "string",
        "timeZone": "UTC",
        "userLocale": "en",
        "fields[]": [
            "Batch Number",
            "The goal of the campaign",
            "The roadmap of the campaign",
            "Start date",
            "End date",
            "phone_number"
        ]
    }
    
    while True:
        if offset:
            params["offset"] = offset
        
        res = requests.get(url, headers=headers, params=params)
        
        if res.status_code != 200:
            error_data = res.json() if res.content else {}
            error_msg = error_data.get("error", {}).get("message", f"Failed to fetch campaigns: {res.status_code}")
            print(f"Error fetching campaigns: {error_msg}")
            print(f"Response: {res.text}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=error_msg
            )
        
        data = res.json()
        records = data.get("records", [])
        print(f"Fetched {len(records)} records from Airtable")
        all_records.extend(records)
        offset = data.get("offset")
        if not offset:
            break
    
    print(f"Total records fetched: {len(all_records)}")
    
    campaigns = []
    for record in all_records:
        fields = record.get("fields", {})
        
        # Debug: print first record fields
        if len(campaigns) == 0:
            print(f"\n=== First record fields ===")
            for field_name, field_value in fields.items():
                print(f"  - {field_name}: {type(field_value).__name__} = {field_value}")
            print(f"===========================\n")
        
        campaigns.append({
            "batch_id": fields.get("Batch Number"),
            "goal": fields.get("The goal of the campaign"),
            "roadmap": fields.get("The roadmap of the campaign"),
            "start_date": fields.get("Start date"),
            "end_date": fields.get("End date"),
            "phone_numbers": fields.get("phone_number", [])
        })
    
    print(f"Returning {len(campaigns)} campaigns")
    
    return {
        "campaigns": campaigns,
        "total": len(campaigns)
    }


@app.put("/campaigns/{record_id}")
def update_campaign(
    record_id: str,
    update: BatchUpdate,
    user=Depends(verify_token)
):
    """Update a campaign by its record ID or Batch Number"""
    table_name = "Batches"
    
    # Check if record_id is a Batch Number (numeric) or Airtable record ID (starts with "rec")
    actual_record_id = record_id
    if not record_id.startswith("rec"):
        # It's likely a Batch Number, try to get the record ID
        batch_record_id = get_batch_record_id_by_batch_number(record_id)
        if batch_record_id:
            actual_record_id = batch_record_id
        else:
            raise HTTPException(
                status_code=404,
                detail=f"Campaign with Batch Number '{record_id}' not found"
            )
    
    url = f"https://api.airtable.com/v0/{base_id}/{table_name}/{actual_record_id}"
    
    headers = {
        "Authorization": f"Bearer {AIRTABLE_TOKEN}",
        "Content-Type": "application/json",
    }
    
    # First, get the current record to preserve existing values
    get_response = requests.get(url, headers=headers)
    if get_response.status_code != 200:
        raise HTTPException(
            status_code=404,
            detail="Campaign not found"
        )
    
    current_record = get_response.json()
    current_fields = current_record.get("fields", {})
    
    # Build update fields
    update_fields = {}
    
    # Update goal if provided
    if update.goal is not None:
        update_fields["The goal of the campaign"] = update.goal
    
    # Update roadmap if provided
    if update.roadmap is not None:
        update_fields["The roadmap of the campaign"] = update.roadmap
    
    # Handle start_date and end_date
    start_date = None
    end_date = None
    
    if update.start_date is not None:
        # Parse start date
        try:
            start_date_str = update.start_date.replace("Z", "+00:00")
            if "T" not in start_date_str:
                start_date_str += "T00:00:00"
            
            start_date = datetime.datetime.fromisoformat(start_date_str)
            if start_date.tzinfo is None:
                start_date = start_date.replace(tzinfo=datetime.timezone.utc)
        except Exception as e:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid start_date format: {str(e)}"
            )
        
        update_fields["Start date"] = start_date.isoformat()
        
        # Calculate end_date
        if update.estimated_time_seconds is not None:
            # Use provided estimated_time_seconds
            end_date = start_date + datetime.timedelta(seconds=update.estimated_time_seconds)
        else:
            # Try to calculate from current end_date
            current_start = current_fields.get("Start date")
            current_end = current_fields.get("End date")
            
            if current_start and current_end:
                try:
                    # Parse current dates to calculate duration
                    if isinstance(current_start, str):
                        current_start_dt = datetime.datetime.fromisoformat(current_start.replace("Z", "+00:00"))
                    else:
                        current_start_dt = current_start
                    
                    if isinstance(current_end, str):
                        current_end_dt = datetime.datetime.fromisoformat(current_end.replace("Z", "+00:00"))
                    else:
                        current_end_dt = current_end
                    
                    duration = current_end_dt - current_start_dt
                    end_date = start_date + duration
                except Exception:
                    # If we can't calculate, use current end_date
                    end_date = current_end
            else:
                # Default to 5 minutes if we can't calculate
                end_date = start_date + datetime.timedelta(seconds=300)
        
        update_fields["End date"] = end_date.isoformat()
    
    # Handle phone_numbers (linked records)
    if update.phone_numbers is not None:
        # Get client record IDs for the phone numbers
        client_record_ids = []
        missing_numbers = []
        
        for phone_number in update.phone_numbers:
            client_record_id = get_client_record_id_by_phone(phone_number)
            
            if not client_record_id:
                missing_numbers.append(phone_number)
            else:
                client_record_ids.append(client_record_id)
        
        if missing_numbers:
            raise HTTPException(
                status_code=400,
                detail=f"Phone numbers not found in Clients table: {', '.join(missing_numbers)}"
            )
        
        # Get the linked field name
        linked_field_name = get_linked_field_name("Batches")
        
        if not linked_field_name:
            # Try common field names
            possible_field_names = [
                "phone_number",
                "Client",
                "Clients",
                "Phone number",
                "Phone",
                "Client ID"
            ]
        else:
            possible_field_names = [linked_field_name]
        
        # Try to update with each possible field name
        linked_field_updated = False
        for field_name in possible_field_names:
            test_fields = update_fields.copy()
            test_fields[field_name] = client_record_ids
            
            test_body = {"fields": test_fields}
            
            response = requests.patch(url, json=test_body, headers=headers)
            
            if response.status_code < 400:
                linked_field_updated = True
                print(f"✅ Successfully updated campaign {record_id} with field name: '{field_name}'")
                return response.json()
            else:
                error_text = response.text
                if "UNKNOWN_FIELD_NAME" not in error_text:
                    # Field exists but there's another error
                    raise HTTPException(
                        status_code=400,
                        detail=error_text
                    )
        
        if not linked_field_updated:
            raise HTTPException(
                status_code=400,
                detail=f"Could not find correct field name for linked record. Tried: {possible_field_names}"
            )
    
    # If no phone_numbers update, just update other fields
    if update_fields:
        body = {"fields": update_fields}
        response = requests.patch(url, json=body, headers=headers)
        
        if response.status_code >= 400:
            error_data = response.json() if response.content else {}
            error_msg = error_data.get("error", {}).get("message", "Failed to update campaign")
            raise HTTPException(
                status_code=400,
                detail=error_msg
            )
        
        return response.json()
    
    # If nothing to update
    return {"message": "No fields to update"}

