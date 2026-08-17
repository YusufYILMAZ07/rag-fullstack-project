import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langchain_core.documents import Document
from pydantic import BaseModel
from faster_whisper import WhisperModel
from langchain_community.document_loaders import PyPDFLoader
from langchain_community.vectorstores import Chroma
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_ollama import ChatOllama


# Uygulamanın temel ayarları: yerel çalışma klasörü, vektör veritabanı ve sabit kullanıcı.
BASE_DIR = Path(__file__).resolve().parent
CHROMA_DIR = BASE_DIR / "chroma_db"
# Üretilen ders notları tekrar tekrar LLM'e sorulmasın diye burada saklanır.
STUDY_NOTES_DIR = BASE_DIR / "study_notes_cache"
DEFAULT_USER_ID = "test_user_1"
OLLAMA_MODEL = "llama3"
WHISPER_MODEL_NAME = "base"

# Ders notu üretirken LLM'e gönderilecek en fazla karakter sayısı.
# Llama 3'ün bağlam penceresini aşmamak ve CPU'da makul sürede kalmak için sınırlı tutuluyor.
STUDY_NOTES_CONTEXT_BUDGET = 12000

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("egitim_asistani")



def _create_embeddings() -> HuggingFaceEmbeddings:
	# Embedding modeli tek sefer oluşturulup cache'lenir; ilk çağrıda probe vektör ile doğrulanır.
	embeddings = HuggingFaceEmbeddings(
		model_name="sentence-transformers/all-MiniLM-L6-v2",
		model_kwargs={"device": "cpu"},
		encode_kwargs={"normalize_embeddings": True},
	)

	probe_vector = embeddings.embed_query("embedding doğrulama metni")
	if not probe_vector:
		raise RuntimeError("HuggingFaceEmbeddings boş vektör döndürdü.")
	if all(value == 0 for value in probe_vector):
		raise RuntimeError("HuggingFaceEmbeddings sıfır vektör döndürdü.")

	return embeddings


@lru_cache(maxsize=1)
def get_embeddings() -> HuggingFaceEmbeddings:
	return _create_embeddings()


# Whisper modeli uygulama ilk açılırken yüklenir; böylece her istekte tekrar yükleme yapılmaz.
WHISPER = WhisperModel(WHISPER_MODEL_NAME, device="cpu", compute_type="int8")


# Ollama ile çalışan yerel Llama 3 istemcisi.
LLM = ChatOllama(model=OLLAMA_MODEL, base_url="http://localhost:11434", temperature=0)

# Ders notu üretimi uzun bağlam ister. Ollama'nın varsayılan bağlam penceresi (2048) yetmediği için
# metnin sessizce kırpılmaması adına ayrı ve geniş pencereli bir istemci kullanıyoruz.
LLM_LONG_CONTEXT = ChatOllama(
	model=OLLAMA_MODEL,
	base_url="http://localhost:11434",
	temperature=0.2,
	num_ctx=8192,
)


app = FastAPI(title="Eğitim Asistanı ve Odak Koçu API", version="1.0.0")

app.add_middleware(
	CORSMiddleware,
	allow_origins=["*"],
	# Kimlik bilgisi (cookie/authorization) kullanılmıyor. Tarayıcılar "*" origin ile
	# allow_credentials=True kombinasyonunu reddettiği için bilinçli olarak False bırakıyoruz.
	allow_credentials=False,
	allow_methods=["*"],
	allow_headers=["*"],
)


class AskRequest(BaseModel):
	# Kullanıcı sorusu. RAG akışında bağlam ile birlikte Llama 3'e gönderilir.
	question: str

	# Hangi dersin belgeleriyle cevap üretileceğini belirler.
	course_name: str


@lru_cache(maxsize=1)
def get_vectorstore() -> Chroma:
	# Chroma istemcisi tek sefer açılıp yeniden kullanılır; her istekte yeni bir
	# kalıcı istemci açmak (disk erişimi + client kurulumu) gereksiz maliyet yaratır.
	# chromadb istemcisi süreç içinde thread-safe olduğundan to_thread ile paylaşılabilir.
	CHROMA_DIR.mkdir(parents=True, exist_ok=True)
	return Chroma(
		collection_name="education_assistant",
		embedding_function=get_embeddings(),
		persist_directory=str(CHROMA_DIR),
	)


def build_metadata_filter(course_name: str) -> Dict[str, Any]:
	# Sorguları sadece sabit kullanıcı ve ilgili ders ile sınırlandırıyoruz.
	return {"$and": [{"user_id": DEFAULT_USER_ID}, {"course_name": course_name}]}


async def transcribe_audio_file(file_path: str) -> str:
	# faster-whisper senkron çalıştığı için ağır işi ayrı iş parçacığında çalıştırıyoruz.
	def _run_transcription() -> str:
		segments, _info = WHISPER.transcribe(file_path)
		return " ".join(segment.text.strip() for segment in segments if segment.text.strip())

	return await asyncio.to_thread(_run_transcription)


async def generate_llm_text(prompt: str, llm: Optional[ChatOllama] = None) -> str:
	# Llama 3 çağrısını da event loop'u bloklamamak için thread'e alıyoruz.
	selected_llm = llm or LLM

	def _run() -> str:
		response = selected_llm.invoke(prompt)
		return response.content if hasattr(response, "content") else str(response)

	return await asyncio.to_thread(_run)


def safe_temp_file_path(original_name: Optional[str], suffix_fallback: str) -> str:
	# Yüklenen dosyanın uzantısını koruyup geçici bir dosya yolu oluşturuyoruz.
	suffix = Path(original_name).suffix if original_name else suffix_fallback
	with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
		return temp_file.name


def split_documents_to_chunks(documents: List[Any], chunk_size: int = 1000) -> List[Document]:
	# Ek bir text-splitter paketi eklememek için PDF sayfalarını basit ve kontrollü biçimde parçalıyoruz.
	chunks: List[Document] = []

	for document in documents:
		content = (document.page_content or "").strip()
		metadata = dict(document.metadata or {})

		if not content.strip():
			continue

		for start in range(0, len(content), chunk_size):
			end = start + chunk_size
			chunk_text = content[start:end].strip()
			if not chunk_text:
				continue

			chunk_metadata = dict(metadata)
			chunk_metadata["chunk_index"] = len(chunks)

			chunks.append(Document(page_content=chunk_text, metadata=chunk_metadata))

	return chunks


def save_upload_to_path(source_file: Any, destination_path: str) -> None:
	# Yüklenen dosyayı diske senkron kopyalar. Bloklayıcı olduğu için thread'de çağrılır.
	with open(destination_path, "wb") as buffer:
		shutil.copyfileobj(source_file, buffer)


def index_pdf_sync(temp_path: str, filename: str, course_name: str, study_focus: str) -> int:
	# PDF okuma, parçalama, embedding ve Chroma'ya yazma; hepsi senkron ve CPU/IO ağırlıklı.
	# Event loop'u bloklamamak için endpoint'ten asyncio.to_thread ile çağrılır.
	loader = PyPDFLoader(temp_path)
	documents = loader.load()

	chunks = split_documents_to_chunks(documents, chunk_size=1000)
	if not chunks:
		# İçerik çıkarılamadı: çağıran taraf bunu 400'e çevirir.
		raise ValueError("PDF içinden indekslenecek metin çıkarılamadı.")

	normalized_focus = (study_focus or "").strip()
	for chunk in chunks:
		chunk.metadata.update(
			{
				"user_id": DEFAULT_USER_ID,
				"course_name": course_name,
				"study_focus": normalized_focus,
				"source_file": filename or "",
			}
		)

	# add_documents kalıcı istemcide otomatik olarak persist eder; ayrı persist() gerekmez.
	get_vectorstore().add_documents(chunks)
	return len(chunks)


@app.get("/health")
async def health() -> Dict[str, str]:
	# Basit sağlık kontrolü endpoint'i.
	return {"status": "ok"}


@app.post("/api/v1/analyze-lecture")
async def analyze_lecture(file: UploadFile = File(...)) -> JSONResponse:
	# Ses dosyasını geçici dosyaya kaydediyoruz.
	temp_path = safe_temp_file_path(file.filename, ".audio")

	try:
		with open(temp_path, "wb") as buffer:
			shutil.copyfileobj(file.file, buffer)

		# Ses dosyasını yazıya çevir.
		transcript = await transcribe_audio_file(temp_path)

		if not transcript.strip():
			raise HTTPException(status_code=400, detail="Ses dosyasından metin üretilemedi.")

		# Transcript'i yerel Llama 3'e gönderip sınav odaklı özet çıkarıyoruz.
		prompt = (
			"Sen bir akademik asistansın. Aşağıdaki ders dökümünü analiz et. "
			"Sınavda çıkabilecek yerleri özetle.\n\n"
			f"Ders dökümü:\n{transcript}"
		)
		try:
			summary = await generate_llm_text(prompt)
		except Exception as exc:
			raise HTTPException(status_code=500, detail=f"Llama 3 analiz sırasında hata verdi: {exc}")

		return JSONResponse(
			content={
				"user_id": DEFAULT_USER_ID,
				"transcript": transcript,
				"summary": summary,
			}
		)
	except HTTPException:
		raise
	except Exception as exc:
		raise HTTPException(status_code=500, detail=f"Ders analizi sırasında beklenmeyen hata oluştu: {exc}")
	finally:
		# Geçici dosya her durumda temizlenir.
		try:
			os.remove(temp_path)
		except FileNotFoundError:
			pass


@app.post("/api/v1/upload-pdf")
async def upload_pdf(
	pdf: UploadFile = File(..., alias="pdf"),
	course_name: str = Form(...),
	study_focus: str = Form(""),
) -> JSONResponse:
	# PDF'yi geçici dosyaya kaydedip PyPDFLoader ile okuyoruz. Ağır işler thread'e alınır.
	temp_path = safe_temp_file_path(pdf.filename, ".pdf")

	try:
		await asyncio.to_thread(save_upload_to_path, pdf.file, temp_path)
		chunks_saved = await asyncio.to_thread(
			index_pdf_sync, temp_path, pdf.filename or "", course_name, study_focus
		)

		return JSONResponse(
			content={
				"message": "PDF başarıyla işlendi ve vektör veritabanına kaydedildi.",
				"user_id": DEFAULT_USER_ID,
				"course_name": course_name,
				"chunks_saved": chunks_saved,
			}
		)
	except ValueError as exc:
		# Metin çıkarılamadı gibi durumlar istemci hatasıdır.
		logger.warning("PDF indekslenemedi: %s", exc)
		raise HTTPException(status_code=400, detail=str(exc))
	except Exception as exc:
		logger.exception("PDF yükleme sırasında beklenmeyen hata")
		raise HTTPException(status_code=500, detail=str(exc))
	finally:
		# Geçici PDF dosyasını her durumda temizliyoruz.
		try:
			os.remove(temp_path)
		except FileNotFoundError:
			pass


@app.post("/api/v1/ask")
async def ask(request: AskRequest) -> JSONResponse:
	try:
		vectorstore = get_vectorstore()
		metadata_filter = build_metadata_filter(request.course_name)

		# Sadece ilgili kullanıcı ve ders etiketli dokümanları çekiyoruz.
		# similarity_search sorgu embedding'i hesaplar (CPU) — event loop'u bloklamamak için thread'e alınır.
		retrieved_docs = await asyncio.to_thread(
			vectorstore.similarity_search,
			request.question,
			k=4,
			filter=metadata_filter,
		)

		context_parts: List[str] = []
		for index, doc in enumerate(retrieved_docs, start=1):
			context_parts.append(f"[Kaynak {index}] {doc.page_content}")

		context_text = "\n\n".join(context_parts) if context_parts else "İlgili bağlam bulunamadı."

		# RAG prompt'u: önce ilgili bağlam, sonra kullanıcı sorusu.
		prompt = (
			"Sen bir eğitim asistanısın. Aşağıdaki bağlamı kullanarak kısa, net ve doğru cevap ver. "
			"Cevabın tamamı Türkçe olsun. "
			"Eğer bağlam yetersizse bunu açıkça söyle.\n\n"
			f"Bağlam:\n{context_text}\n\n"
			f"Soru: {request.question}"
		)
		try:
			answer = await generate_llm_text(prompt)
		except Exception as exc:
			raise HTTPException(status_code=500, detail=f"Llama 3 cevap üretirken hata verdi: {exc}")

		return JSONResponse(
			content={
				"user_id": DEFAULT_USER_ID,
				"course_name": request.course_name,
				"answer": answer,
				"retrieved_documents": len(retrieved_docs),
			}
		)
	except HTTPException:
		raise
	except Exception as exc:
		raise HTTPException(status_code=500, detail=f"Soru-cevap sırasında beklenmeyen hata oluştu: {exc}")


def load_course_documents(course_name: str) -> List[Dict[str, Any]]:
	# Bir dersin tüm chunk'larını, PDF ve sayfa sırasını koruyacak şekilde getirir.
	vectorstore = get_vectorstore()
	data = vectorstore.get(
		where=build_metadata_filter(course_name),
		include=["documents", "metadatas"],
	)

	documents = data.get("documents") or []
	metadatas = data.get("metadatas") or []

	items: List[Dict[str, Any]] = []
	for index, content in enumerate(documents):
		metadata = metadatas[index] if index < len(metadatas) else {}
		items.append({"content": content or "", "metadata": metadata or {}})

	# Aynı derse birden fazla PDF yüklenmiş olabilir; önce dosyaya, sonra chunk sırasına göre diziyoruz.
	items.sort(
		key=lambda item: (
			str(item["metadata"].get("source_file", "")),
			int(item["metadata"].get("chunk_index", 0) or 0),
		)
	)
	return items


def build_notes_context(items: List[Dict[str, Any]]) -> tuple:
	# Belgenin tamamı LLM'e sığmayabilir. Baştan kesmek yerine belge boyunca eşit aralıklarla
	# örnekleyerek her bölümden temsilci alıyoruz; böylece özet tüm üniteyi kapsar.
	contents = [item["content"].strip() for item in items if item["content"].strip()]
	if not contents:
		return "", 0

	total_length = sum(len(content) for content in contents)
	if total_length <= STUDY_NOTES_CONTEXT_BUDGET:
		return "\n\n".join(contents), len(contents)

	average_length = max(1, total_length // len(contents))
	max_chunks = max(1, STUDY_NOTES_CONTEXT_BUDGET // average_length)

	if max_chunks >= len(contents):
		selected = contents
	elif max_chunks == 1:
		selected = [contents[0]]
	else:
		step = (len(contents) - 1) / (max_chunks - 1)
		indexes = sorted({round(position * step) for position in range(max_chunks)})
		selected = [contents[index] for index in indexes]

	return "\n\n".join(selected), len(selected)


def notes_cache_path(course_name: str) -> Path:
	# Ders adı Türkçe karakter içerebildiği için dosya adına sadeleştirilmiş hali + kısa hash yazılır.
	STUDY_NOTES_DIR.mkdir(parents=True, exist_ok=True)
	slug = re.sub(r"[^a-z0-9]+", "-", course_name.strip().lower()).strip("-") or "ders"
	digest = hashlib.sha1(course_name.strip().encode("utf-8")).hexdigest()[:8]
	return STUDY_NOTES_DIR / f"{slug}-{digest}.json"


def read_notes_cache(course_name: str) -> Optional[Dict[str, Any]]:
	cache_path = notes_cache_path(course_name)
	if not cache_path.exists():
		return None

	try:
		with cache_path.open("r", encoding="utf-8") as cache_file:
			return json.load(cache_file)
	except (json.JSONDecodeError, OSError):
		# Bozuk cache dosyası üretimi engellememeli; yok sayıp yeniden üretiyoruz.
		return None


def write_notes_cache(course_name: str, payload: Dict[str, Any]) -> None:
	try:
		with notes_cache_path(course_name).open("w", encoding="utf-8") as cache_file:
			json.dump(payload, cache_file, ensure_ascii=False, indent=2)
	except OSError as exc:
		# Cache yazılamazsa cevabı yine de döndürüyoruz, sadece bir sonraki istek tekrar üretir.
		logger.warning("Ders notu cache'i yazılamadı: %s", exc)


@app.get("/api/v1/courses")
async def list_courses() -> JSONResponse:
	# Menüde gösterilecek ders listesi doğrudan vektör veritabanındaki metadatadan çıkarılır.
	try:
		vectorstore = get_vectorstore()
		data = await asyncio.to_thread(
			vectorstore.get, where={"user_id": DEFAULT_USER_ID}, include=["metadatas"]
		)
		metadatas = data.get("metadatas") or []

		grouped: Dict[str, Dict[str, Any]] = {}
		for metadata in metadatas:
			course_name = (metadata or {}).get("course_name")
			if not course_name:
				continue

			entry = grouped.setdefault(
				course_name,
				{"course_name": course_name, "chunk_count": 0, "source_files": set()},
			)
			entry["chunk_count"] += 1

			source_file = (metadata or {}).get("source_file")
			if source_file:
				entry["source_files"].add(source_file)

		courses = [
			{
				"course_name": entry["course_name"],
				"chunk_count": entry["chunk_count"],
				"source_files": sorted(entry["source_files"]),
			}
			for entry in grouped.values()
		]
		courses.sort(key=lambda course: course["course_name"].lower())

		return JSONResponse(content={"courses": courses})
	except Exception as exc:
		raise HTTPException(status_code=500, detail=f"Ders listesi alınırken hata oluştu: {exc}")


@app.get("/api/v1/study-notes")
async def study_notes(course_name: str, refresh: bool = False) -> JSONResponse:
	course = (course_name or "").strip()
	if not course:
		raise HTTPException(status_code=400, detail="course_name parametresi zorunludur.")

	items = await asyncio.to_thread(load_course_documents, course)
	if not items:
		raise HTTPException(
			status_code=404,
			detail=f"'{course}' dersi için yüklenmiş bir PDF bulunamadı.",
		)

	# Üretim CPU'da dakikalar sürebildiği için sonuç cache'lenir.
	# Derse yeni PDF eklendiğinde chunk sayısı değişir ve not otomatik olarak yenilenir.
	cached_payload = read_notes_cache(course)
	if cached_payload and not refresh and cached_payload.get("chunk_count") == len(items):
		cached_payload["cached"] = True
		return JSONResponse(content=cached_payload)

	context_text, used_chunk_count = build_notes_context(items)
	if not context_text:
		raise HTTPException(status_code=400, detail="Ders içeriğinden metin çıkarılamadı.")

	# Kullanıcının yükleme sırasında girdiği odak alanı varsa sınav notlarını ona göre yönlendiriyoruz.
	study_focus = ""
	for item in items:
		candidate = (item["metadata"].get("study_focus") or "").strip()
		if candidate:
			study_focus = candidate
			break

	summary_prompt = (
		"Sen deneyimli bir üniversite ders asistanısın. Aşağıda '" + course + "' dersine ait "
		"ders notlarından alınan bölümler var.\n\n"
		"Görevin: Bu içeriğin önemli kısımlarını kapsayan, düzenli ve okunması keyifli bir ÖZET hazırlamak.\n"
		"Kurallar:\n"
		"- Cevabın tamamı Türkçe olsun.\n"
		"- Markdown kullan: '## ' ile alt başlıklar, '- ' ile maddeler.\n"
		"- Ana konuları, tanımları ve temel kavramları vurgula.\n"
		"- Sadece verilen içeriğe dayan, bilgi uydurma.\n"
		"- Giriş cümlesi veya 'İşte özet' gibi ifadeler yazma, doğrudan özete başla.\n\n"
		f"Ders içeriği:\n{context_text}"
	)

	focus_line = (
		f"\nÖğrencinin belirttiği odak alanı: {study_focus}\n" if study_focus else "\n"
	)

	exam_prompt = (
		"Sen '" + course + "' dersini veren tecrübeli bir öğretim üyesisin. "
		"Aşağıdaki ders içeriğine bakarak öğrencinin sınav hazırlığı için kritik noktaları çıkar."
		+ focus_line
		+ "\nCevabını tam olarak şu üç başlıkla ver:\n"
		"## Sınavda Kesin Dikkat Edilmesi Gerekenler\n"
		"## Çıkması Muhtemel Konular ve Sorular\n"
		"## Hocanın Sorabileceği İnce Detaylar\n\n"
		"Kurallar:\n"
		"- Cevabın tamamı Türkçe olsun.\n"
		"- Her başlık altında '- ' ile madde madde yaz.\n"
		"- Somut ol: kontrol/kavram adlarını, özellikleri ve farkları açıkça yaz.\n"
		"- Sadece verilen içeriğe dayan, bilgi uydurma.\n\n"
		f"Ders içeriği:\n{context_text}"
	)

	try:
		summary = await generate_llm_text(summary_prompt, LLM_LONG_CONTEXT)
		exam_points = await generate_llm_text(exam_prompt, LLM_LONG_CONTEXT)
	except Exception as exc:
		raise HTTPException(status_code=500, detail=f"Llama 3 ders notu üretirken hata verdi: {exc}")

	source_files = sorted(
		{
			str(item["metadata"].get("source_file", "")).strip()
			for item in items
			if str(item["metadata"].get("source_file", "")).strip()
		}
	)

	payload: Dict[str, Any] = {
		"user_id": DEFAULT_USER_ID,
		"course_name": course,
		"summary": summary.strip(),
		"exam_points": exam_points.strip(),
		"chunk_count": len(items),
		"analyzed_chunk_count": used_chunk_count,
		"source_files": source_files,
		"study_focus": study_focus,
		"generated_at": datetime.now().isoformat(timespec="seconds"),
		"cached": False,
	}

	write_notes_cache(course, payload)
	return JSONResponse(content=payload)


if __name__ == "__main__":
	# Doğrudan çalıştırma senaryosu için yerel sunucu başlatılır.
	import uvicorn

	uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
