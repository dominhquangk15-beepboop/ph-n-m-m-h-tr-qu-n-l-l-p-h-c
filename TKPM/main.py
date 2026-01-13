# main.py - PHIÊN BẢN LIÊN KẾT DỮ LIỆU HOÀN CHỈNH
from fastapi import FastAPI, File, UploadFile, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
import face_recognition
import shutil
import os
import pickle
import math
import uuid
import json
from datetime import datetime
import pandas as pd 
from fastapi.responses import FileResponse
import zipfile
import io

app = FastAPI()
os.makedirs("temp_images", exist_ok=True)
DB_FILE = "database.pkl"

# --- CẤU HÌNH ---
SCHOOL_LAT = 10.9297871
SCHOOL_LON = 108.1158097
ALLOWED_RADIUS = 5000 
MIN_FACE_SIZE = 50

# --- CẤU TRÚC DỮ LIỆU MỚI ---
# fake_database: { "username": encoding }  <-- Dùng Username làm key thay vì tên thật
# users: { "username": { "pass": "...", "name": "...", "role": "...", "classes": [...] } }
# schedule_list: [ { "id":..., "name": "Toán", ... } ]

global_data = { 
    "fake_database": {}, 
    "attendance_log": {},
    "schedule_list": [], 
    "current_session": None,
    "users": {} # Lưu tài khoản đăng nhập
}

# --- HÀM HỖ TRỢ ---
def save_data():
    with open(DB_FILE, "wb") as f: pickle.dump(global_data, f)

def load_data():
    global global_data
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "rb") as f:
            saved = pickle.load(f)
            # Merge dữ liệu cũ nếu thiếu key mới
            for key in global_data:
                if key not in saved: saved[key] = global_data[key]
            global_data = saved

    # TẠO ADMIN MẶC ĐỊNH NẾU CHƯA CÓ
    if "admin" not in global_data["users"]:
        global_data["users"]["admin"] = {
            "pass": "123", "name": "Giáo Viên (Admin)", "role": "admin", "classes": []
        }
        save_data()
        print("✅ Đã tạo tài khoản mặc định: admin / 123")

def calculate_distance(lat1, lon1, lat2, lon2):
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi/2)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dlambda/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

def get_current_class():
    now = datetime.now()
    wd, time_str = now.weekday(), now.strftime("%H:%M")
    for item in global_data["schedule_list"]:
        if int(item["day"]) == wd and item["start"] <= time_str <= item["end"]: return item["name"]
    return None

def auto_reset_session():
    active = get_current_class()
    saved = global_data.get("current_session")
    if active != saved:
        global_data["attendance_log"] = {} # Reset điểm danh ca mới
        global_data["current_session"] = active
        save_data()

@app.on_event("startup")
async def startup_event(): load_data()

# --- ROUTES ---

@app.get("/login", response_class=HTMLResponse)
async def login_page():
    with open("login.html", "r", encoding="utf-8") as f: return f.read()

@app.post("/api/login")
async def api_login(response: Response, username: str = Form(...), password: str = Form(...)):
    # Đọc từ Database thay vì Hardcode
    user = global_data["users"].get(username)
    
    if not user or user["pass"] != password:
        return {"status": "fail", "message": "Sai tài khoản hoặc mật khẩu"}
    
    response.set_cookie(key="user_role", value=user["role"])
    response.set_cookie(key="username", value=username)
    return {"status": "success", "role": user["role"]}

@app.get("/logout")
async def logout(response: Response):
    response.delete_cookie("user_role")
    response.delete_cookie("username")
    return RedirectResponse(url="/login")

@app.get("/")
async def root(request: Request):
    role = request.cookies.get("user_role")
    if role == "admin": return RedirectResponse(url="/quan-ly")
    elif role == "student": return RedirectResponse(url="/student-dashboard")
    return RedirectResponse(url="/login")

# --- DASHBOARD & PAGES ---

@app.get("/student-dashboard", response_class=HTMLResponse)
async def student_dashboard_page(request: Request):
    if not request.cookies.get("user_role"): return RedirectResponse(url="/login")
    with open("student_dashboard.html", "r", encoding="utf-8") as f: return f.read()

@app.get("/diem-danh-page", response_class=HTMLResponse)
async def attendance_page(request: Request):
    if not request.cookies.get("user_role"): return RedirectResponse(url="/login")
    with open("index.html", "r", encoding="utf-8") as f: return f.read()

@app.get("/quan-ly", response_class=HTMLResponse)
async def teacher_page(request: Request):
    if request.cookies.get("user_role") != "admin": return RedirectResponse(url="/login")
    with open("dashboard.html", "r", encoding="utf-8") as f: return f.read()

# --- API QUẢN TRỊ NÂNG CAO ---

@app.get("/api/my-classes")
async def get_my_classes(request: Request):
    username = request.cookies.get("username")
    user = global_data["users"].get(username) # Lấy user từ DB
    
    if not user or user["role"] != "student": return []

    auto_reset_session()
    current_active = global_data.get("current_session")

    class_data = []
    # Lấy danh sách lớp từ DB của user đó
    for subject in user.get("classes", []):
        is_active = (subject == current_active)
        class_data.append({"name": subject, "active": is_active})
    return class_data

@app.post("/dang-ky-full/")
async def register_full(
    username: str = Form(...),
    password: str = Form(...),
    fullname: str = Form(...),
    classes: str = Form(...), # Nhận chuỗi JSON: '["Toán", "Lý"]'
    file: UploadFile = File(...)
):
    # Check trùng
    if username in global_data["users"]:
        return {"status": "error", "message": "Tên đăng nhập đã tồn tại!"}

    # Xử lý ảnh
    path = f"temp_images/{file.filename}"
    with open(path, "wb+") as b: shutil.copyfileobj(file.file, b)
    
    try:
        img = face_recognition.load_image_file(path)
        enc = face_recognition.face_encodings(img)[0]
        
        # 1. Lưu Face Data (Key là username)
        global_data["fake_database"][username] = enc
        
        # 2. Lưu User Info
        class_list = json.loads(classes) # Chuyển chuỗi về list
        global_data["users"][username] = {
            "pass": password,
            "name": fullname,
            "role": "student",
            "classes": class_list
        }
        
        save_data()
        return {"status": "success", "message": f"Đã tạo HS: {fullname}"}
    except Exception as e:
        print(e)
        return {"status": "error", "message": "Lỗi ảnh hoặc dữ liệu!"}

@app.get("/api/danh-sach-full")
async def get_list_full():
    """API lấy danh sách học sinh hiển thị Full thông tin"""
    auto_reset_session()
    current_subject = global_data.get("current_session") or "Không có tiết học"
    
    student_list = []
    # Duyệt qua các user là student
    for username, info in global_data["users"].items():
        if info["role"] != "student": continue
        
        # Lấy trạng thái điểm danh
        log = global_data["attendance_log"].get(username, {})
        status = "Đã đến ✅" if log else "Vắng mặt"
        
        student_list.append({
            "username": username,
            "name": info["name"],
            "classes": ", ".join(info["classes"]),
            "status": status,
            "time": log.get("time", ""),
            "note": f"Cách {int(log.get('distance', 0))}m" if log else ""
        })
        
    return {"subject": current_subject, "students": student_list}

# Tìm đến đoạn API /diem-danh/ và thay thế bằng đoạn này:

@app.post("/diem-danh/")
async def check_attendance(request: Request, lat: float = Form(...), lon: float = Form(...), file: UploadFile = File(...)):
    # 1. CẬP NHẬT TRẠNG THÁI LỚP HỌC
    auto_reset_session()
    active_class = global_data.get("current_session")
    
    if not active_class:
        return {"status": "fail", "message": "Hiện tại không có tiết học nào diễn ra!"}

    # 2. LẤY THÔNG TIN NGƯỜI DÙNG TỪ COOKIE
    current_username = request.cookies.get("username")
    current_user_info = global_data["users"].get(current_username)
    
    if not current_user_info:
        return {"status": "fail", "message": "Vui lòng đăng nhập lại!"}

    # --- KHÓA BẢO MẬT 1: KIỂM TRA QUYỀN VÀO LỚP (Tài khoản) ---
    # Ví dụ: Sinh viên B đăng nhập nhưng tiết này là Lớp 1 (của Sinh viên A)
    if active_class not in current_user_info.get("classes", []):
        return {
            "status": "fail", 
            "message": f"Xin lỗi {current_user_info['name']}, bạn KHÔNG có tên trong danh sách lớp {active_class}!"
        }

    # --- KHÓA BẢO MẬT 2: KIỂM TRA GPS ---
    if calculate_distance(lat, lon, SCHOOL_LAT, SCHOOL_LON) > ALLOWED_RADIUS:
        return {"status": "fail", "message": "Bạn đang ở quá xa trường học!"}

    # 3. XỬ LÝ ẢNH & NHẬN DIỆN
    path = "temp_capture.jpg"
    with open(path, "wb+") as b: shutil.copyfileobj(file.file, b)
    
    try:
        img = face_recognition.load_image_file(path)
        locs = face_recognition.face_locations(img)
        
        if not locs: return {"status": "fail", "message": "Không tìm thấy khuôn mặt nào!"}
        
        # Kiểm tra chống giả mạo (độ lớn khuôn mặt)
        if (locs[0][1] - locs[0][3]) < MIN_FACE_SIZE: 
            return {"status": "fail", "message": "Khuôn mặt quá nhỏ/xa. Hãy lại gần hơn!"}

        enc = face_recognition.face_encodings(img, locs)[0]
        db = global_data["fake_database"]
        
        # So sánh với database
        matches = face_recognition.compare_faces(list(db.values()), enc)
        
        if True in matches:
            # Tìm ra username của người trong ảnh
            recognized_username = list(db.keys())[matches.index(True)]
            recognized_user_info = global_data["users"].get(recognized_username)
            recognized_name = recognized_user_info['name'] if recognized_user_info else recognized_username

            # --- KHÓA BẢO MẬT 3: ĐỐI CHIẾU DANH TÍNH (Quan trọng nhất) ---
            
            # Trường hợp: Tài khoản là A, nhưng đưa mặt B vào camera
            if recognized_username != current_username:
                return {
                    "status": "fail", 
                    "message": f"Gian lận! Tài khoản là {current_user_info['name']} nhưng khuôn mặt là {recognized_name}."
                }
            
            # Trường hợp: Nhận diện ra người B, và hệ thống check lại xem B có học lớp này không (Double check)
            if active_class not in recognized_user_info.get("classes", []):
                 return {
                    "status": "fail", 
                    "message": f"Sinh viên {recognized_name} không thuộc lớp {active_class}."
                }

            # --- TẤT CẢ HỢP LỆ -> GHI NHẬN ---
            global_data["attendance_log"][current_username] = {
                "time": datetime.now().strftime("%H:%M:%S"), 
                "distance": 0
            }
            save_data()
            
            return {
                "status": "success", 
                "student_name": recognized_user_info["name"], 
                "dist": 0
            }
        else:
            return {"status": "fail", "message": "Khuôn mặt không tồn tại trong hệ thống!"}
            
    except Exception as e:
        print(e)
        return {"status": "fail", "message": "Lỗi xử lý hình ảnh hệ thống"}


# --- CÁC API QUẢN LÝ LỊCH VÀ XÓA (GIỮ NGUYÊN) ---
@app.get("/api/schedule")
async def get_schedule(): return global_data["schedule_list"]
@app.post("/api/schedule")
async def add_schedule(day: int = Form(...), name: str = Form(...), start: str = Form(...), end: str = Form(...)):
    new_item = {"id": str(uuid.uuid4()), "day": day, "name": name, "start": start, "end": end}
    global_data["schedule_list"].append(new_item)
    global_data["schedule_list"].sort(key=lambda x: (x["day"], x["start"]))
    save_data()
    return {"status": "success", "message": "Đã thêm"}
@app.delete("/api/schedule/{item_id}")
async def delete_schedule(item_id: str):
    global_data["schedule_list"] = [x for x in global_data["schedule_list"] if x["id"] != item_id]
    save_data()
    return {"status": "success"}
@app.delete("/api/xoa-hoc-sinh/{username}")
async def delete_student(username: str):
    if username in global_data["users"]:
        del global_data["users"][username]
        if username in global_data["fake_database"]: del global_data["fake_database"][username]
        save_data()
        return {"status": "success"}
    return {"status": "fail"}
# --- BỔ SUNG VÀO main.py (API CẬP NHẬT) ---

@app.put("/api/student/{username}")
async def update_student(
    username: str,
    password: str = Form(None),
    fullname: str = Form(None),
    classes: str = Form(None),
    file: UploadFile = File(None)
):
    """API Sửa thông tin sinh viên"""
    if username not in global_data["users"]:
        return {"status": "fail", "message": "Không tìm thấy sinh viên!"}

    user = global_data["users"][username]

    # 1. Cập nhật thông tin cơ bản
    if password: user["pass"] = password
    if fullname: user["name"] = fullname
    if classes: user["classes"] = json.loads(classes)

    # 2. Cập nhật khuôn mặt (nếu có up ảnh mới)
    if file:
        path = f"temp_images/{file.filename}"
        with open(path, "wb+") as b: shutil.copyfileobj(file.file, b)
        try:
            img = face_recognition.load_image_file(path)
            enc = face_recognition.face_encodings(img)[0]
            global_data["fake_database"][username] = enc
        except:
            return {"status": "error", "message": "Ảnh mới lỗi hoặc không thấy mặt!"}

    save_data()
    return {"status": "success", "message": f"Đã cập nhật sinh viên: {username}"}

@app.put("/api/schedule/{item_id}")
async def update_schedule(
    item_id: str,
    day: int = Form(...),
    name: str = Form(...),
    start: str = Form(...),
    end: str = Form(...)
):
    """API Sửa lịch học"""
    found = False
    for item in global_data["schedule_list"]:
        if item["id"] == item_id:
            item["day"] = day
            item["name"] = name
            item["start"] = start
            item["end"] = end
            found = True
            break
    
    if found:
        # Sắp xếp lại lịch cho đẹp
        global_data["schedule_list"].sort(key=lambda x: (x["day"], x["start"]))
        save_data()
        return {"status": "success", "message": "Đã cập nhật lịch học"}
    
    return {"status": "fail", "message": "Không tìm thấy lịch học"}

# --- API XUẤT EXCEL (ĐÃ CẬP NHẬT CHO DATABASE MỚI) ---
@app.get("/api/export-excel")
async def export_excel():
    data = []
    
    # Duyệt qua danh sách tài khoản trong hệ thống
    for username, info in global_data["users"].items():
        # Chỉ lấy tài khoản là Học sinh (student)
        if info.get("role") != "student": 
            continue
        
        # Kiểm tra xem hôm nay đã điểm danh chưa
        log = global_data["attendance_log"].get(username, {})
        
        # Tạo dòng dữ liệu cho Excel
        row = {
            "Mã Sinh Viên": username,
            "Họ và Tên": info.get("name", ""),
            "Các Lớp Đăng Ký": ", ".join(info.get("classes", [])),
            "Trạng Thái": "Đã đến ✅" if log else "Vắng mặt ❌",
            "Giờ Điểm Danh": log.get("time", ""),
            "Khoảng Cách (m)": int(log.get("distance", 0)) if log else "",
            "Ngày Báo Cáo": datetime.now().strftime("%d/%m/%Y")
        }
        data.append(row)

    # Tạo DataFrame và xuất file
    df = pd.DataFrame(data)
    filename = f"BaoCao_DiemDanh_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    df.to_excel(filename, index=False)

    return FileResponse(
        path=filename, 
        filename=filename, 
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

# --- BỔ SUNG API IMPORT MỚI VÀO CUỐI FILE ---
@app.get("/api/download-template")
async def download_template():
    """Tải file Excel mẫu thông minh (Kèm danh sách môn học thực tế)"""
    
    # 1. LẤY DANH SÁCH MÔN HỌC THỰC TẾ TỪ SERVER
    schedule = global_data.get("schedule_list", [])
    
    # Tạo danh sách tham khảo cho Sheet 2
    ref_data = []
    days = ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ Nhật"]
    
    unique_class_names = set() # Dùng để tạo ví dụ mẫu
    
    for item in schedule:
        unique_class_names.add(item["name"])
        ref_data.append({
            "Môn Học (Copy tên này)": item["name"],
            "Thứ": days[int(item["day"])],
            "Giờ Học": f"{item['start']} - {item['end']}"
        })
    
    # Tạo ví dụ mẫu cho cột 'classes'
    # Nếu hệ thống có môn, lấy 2 môn đầu ghép lại làm mẫu. VD: "Toán, Lý"
    example_classes = ", ".join(list(unique_class_names)[:2]) if unique_class_names else "Toán Cao Cấp, Lập Trình Web"

    # 2. TẠO SHEET 1: NHẬP LIỆU (TEMPLATE)
    main_data = {
        "username": ["nam2024 (Ví dụ)", ""],
        "password": ["123", ""],
        "fullname": ["Nguyễn Văn Nam", ""],
        "classes": [example_classes, ""], # Điền mẫu tự động
        "image_filename": ["nam.jpg", ""]
    }
    df_main = pd.DataFrame(main_data)

    # 3. TẠO SHEET 2: DANH SÁCH MÔN (THAM KHẢO)
    if not ref_data:
        ref_data = [{"Môn Học": "Chưa có lịch học nào trong hệ thống", "Thứ": "", "Giờ Học": ""}]
    df_ref = pd.DataFrame(ref_data)

    # 4. GHI RA FILE EXCEL NHIỀU SHEET
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        # Ghi Sheet nhập liệu
        df_main.to_excel(writer, sheet_name='NHAP_LIEU', index=False)
        
        # Ghi Sheet tham khảo
        df_ref.to_excel(writer, sheet_name='MON_HOC_HIEN_CO', index=False)
        
        # Tùy chỉnh độ rộng cột cho đẹp (Optional)
        workbook = writer.book
        worksheet = writer.sheets['NHAP_LIEU']
        for column_cells in worksheet.columns:
            length = max(len(str(cell.value)) for cell in column_cells)
            worksheet.column_dimensions[column_cells[0].column_letter].width = length + 5

    output.seek(0)
    
    return Response(
        content=output.getvalue(), 
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=Mau_Import_HocSinh.xlsx"}
    )

@app.post("/api/import-students")
async def import_students(
    excel_file: UploadFile = File(...),
    zip_file: UploadFile = File(...)
):
    """Import học sinh từ Excel + Zip ảnh"""
    import_log = []
    success_count = 0
    
    # 1. ĐỌC FILE EXCEL
    try:
        contents = await excel_file.read()
        df = pd.read_excel(io.BytesIO(contents))
        # Chuẩn hóa tên cột (về chữ thường, bỏ khoảng trắng)
        df.columns = [c.lower().strip() for c in df.columns]
    except Exception:
        return {"status": "fail", "message": "Lỗi đọc file Excel. Hãy dùng file mẫu!"}

    # 2. XỬ LÝ FILE ZIP
    try:
        zip_contents = await zip_file.read()
        zip_ref = zipfile.ZipFile(io.BytesIO(zip_contents))
        
        # Tạo thư mục tạm để giải nén
        extract_path = "temp_import_unzip"
        if os.path.exists(extract_path): shutil.rmtree(extract_path)
        os.makedirs(extract_path)
        
        zip_ref.extractall(extract_path)
    except Exception:
        return {"status": "fail", "message": "Lỗi file Zip! Đảm bảo đúng định dạng .zip"}

    # 3. DUYỆT TỪNG DÒNG TRONG EXCEL
    for index, row in df.iterrows():
        try:
            username = str(row['username']).strip()
            # Bỏ qua nếu user đã tồn tại
            if username in global_data["users"]:
                import_log.append(f"❌ {username}: Đã tồn tại")
                continue

            image_name = str(row['image_filename']).strip()
            img_path = os.path.join(extract_path, image_name)

            # Kiểm tra ảnh có trong file zip không
            if not os.path.exists(img_path):
                import_log.append(f"⚠️ {username}: Không tìm thấy ảnh '{image_name}' trong Zip")
                continue

            # Xử lý AI nhận diện
            image = face_recognition.load_image_file(img_path)
            encodings = face_recognition.face_encodings(image)
            
            if len(encodings) == 0:
                import_log.append(f"⚠️ {username}: Ảnh không thấy mặt")
                continue
                
            # Lưu dữ liệu
            global_data["fake_database"][username] = encodings[0]
            
            # Xử lý danh sách lớp (tách dấu phẩy)
            raw_classes = str(row['classes'])
            class_list = [c.strip() for c in raw_classes.split(',')] if raw_classes != 'nan' else []
            
            global_data["users"][username] = {
                "pass": str(row['password']),
                "name": str(row['fullname']),
                "role": "student",
                "classes": class_list
            }
            
            success_count += 1
            
        except Exception as e:
            import_log.append(f"❌ Lỗi dòng {index}: {str(e)}")

    # Dọn dẹp
    shutil.rmtree(extract_path)
    save_data()

    return {
        "status": "success",
        "message": f"Đã thêm thành công {success_count} học sinh.",
        "log": import_log
    }
