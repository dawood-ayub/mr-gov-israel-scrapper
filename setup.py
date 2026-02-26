import requests
from bs4 import BeautifulSoup
import os
import time
import re
from urllib.parse import urljoin, urlparse, unquote
import json
from datetime import datetime
import logging
import hashlib
from concurrent.futures import ThreadPoolExecutor
import threading

class IsraeliTenderScraper:
    def __init__(self, download_folder="downloaded_tenders", max_workers=3):
        self.session = requests.Session()
        self.base_url = "https://mr.gov.il"
        self.download_folder = download_folder
        self.max_workers = max_workers
        self.downloaded_urls = set()
        self.lock = threading.Lock()  
        self.setup_logging()
        self.setup_session()
        self.create_download_folder()
        
    def setup_logging(self):
        class UnicodeFormatter(logging.Formatter):
            def format(self, record):
                msg = super().format(record)
                try:
                    return msg.encode('ascii', 'replace').decode('ascii')
                except:
                    return repr(msg)

        file_handler = logging.FileHandler('scraper.log', encoding='utf-8')
        file_handler.setFormatter(UnicodeFormatter())
        
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(UnicodeFormatter())
        
        logging.basicConfig(
            level=logging.INFO,
            handlers=[file_handler, console_handler]
        )
        self.logger = logging.getLogger(__name__)
        
    def setup_session(self):
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'he-IL,he;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
        })
        
    def create_download_folder(self):
        if not os.path.exists(self.download_folder):
            os.makedirs(self.download_folder)
            self.logger.info(f"Created download folder: {self.download_folder}")
            
    def safe_filename(self, filename):
        if not filename or not filename.strip():
            return "document"
        
        filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        filename = re.sub(r'\s+', ' ', filename).strip()
        
        if re.search(r'[\u0590-\u05FF]', filename):
            clean_filename = re.sub(r'[\u0590-\u05FF]', '', filename).strip()
            if not clean_filename or len(clean_filename.strip()) < 3:
                return f"hebrew_document_{len(filename)}"
            filename = clean_filename
        
        if not filename or len(filename.strip()) < 2:
            return "document"
            
        if len(filename) > 100:
            filename = filename[:100]
            
        return filename.strip() or "document"
        
    def get_url_hash(self, url):
        parsed = urlparse(url)
        normalized_url = f"{parsed.netloc}{parsed.path}"
        return hashlib.md5(normalized_url.encode()).hexdigest()[:8]
        
    def get_page(self, url, retries=2):
        for attempt in range(retries):
            try:
                response = self.session.get(url, timeout=15)
                response.raise_for_status()
                return response
            except requests.RequestException as e:
                self.logger.warning(f"Attempt {attempt + 1} failed for {url}: {str(e)[:100]}")
                if attempt < retries - 1:
                    time.sleep(1)
                else:
                    self.logger.error(f"Failed to get {url} after {retries} attempts")
                    return None
                    
    def extract_tender_links(self, search_url):
        self.logger.info(f"Extracting tender links from search page")
        
        response = self.get_page(search_url)
        if not response:
            return []
            
        soup = BeautifulSoup(response.content, 'html.parser')
        tender_links = []
        
        result_containers = soup.find_all('div', class_='result-container')
        self.logger.info(f"Found {len(result_containers)} tender results")
        
        for container in result_containers:
            try:
                link_element = container.find('a', href=True)
                if link_element:
                    tender_url = urljoin(self.base_url, link_element['href'])
                    
                    title_element = container.find('h2', class_='search-results-content-head')
                    title = title_element.get_text(strip=True) if title_element else "Unknown Title"
                    
                    pub_number = "Unknown"
                    number_spans = container.find_all('span', class_='font-weight-normal number')
                    if number_spans:
                        pub_number = number_spans[0].get_text(strip=True)
                    
                    tender_info = {
                        'url': tender_url,
                        'title': title,
                        'publication_number': pub_number,
                        'extracted_at': datetime.now().isoformat()
                    }
                    
                    tender_links.append(tender_info)
                    self.logger.info(f"Found tender: {pub_number}")
                    
            except Exception as e:
                self.logger.error(f"Error extracting tender info: {str(e)[:100]}")
                continue
                
        return tender_links
        
    def extract_documents_from_tender(self, tender_url):
        self.logger.info(f"Extracting documents from tender page")
        
        response = self.get_page(tender_url)
        if not response:
            return []
            
        soup = BeautifulSoup(response.content, 'html.parser')
        documents = []
        seen_urls = set()
        
        download_links = soup.find_all('a', class_='download-link')
        
        for link in download_links:
            try:
                doc_url = link.get('href')
                if not doc_url:
                    continue
                    
                if doc_url.startswith('/'):
                    doc_url = urljoin(self.base_url, doc_url)
                
                url_hash = self.get_url_hash(doc_url)
                if url_hash in seen_urls:
                    continue
                seen_urls.add(url_hash)
                
                doc_name = link.get('data-name', '')
                
                doc_title = ""
                parent = link.find_parent()
                if parent:
                    text_elements = parent.find_all('p')
                    for elem in text_elements:
                        text = elem.get_text(strip=True)
                        if text and len(text) > 3:
                            doc_title = text
                            break
                
                if doc_title:
                    filename = self.safe_filename(f"{doc_name}_{doc_title}")
                else:
                    filename = self.safe_filename(doc_name) or f"document_{url_hash}"
                
                documents.append({
                    'url': doc_url,
                    'name': doc_name,
                    'title': doc_title,
                    'filename': filename,
                    'url_hash': url_hash
                })
                
            except Exception as e:
                self.logger.error(f"Error extracting document info: {str(e)[:100]}")
                continue
                
        self.logger.info(f"Found {len(documents)} unique documents")
        return documents
        
    def download_document(self, doc_info, tender_folder):
        try:
            with self.lock:
                if doc_info['url_hash'] in self.downloaded_urls:
                    self.logger.info(f"Skipping duplicate: {doc_info['filename'][:50]}")
                    return False
                self.downloaded_urls.add(doc_info['url_hash'])
            
            response = self.get_page(doc_info['url'])
            if not response:
                return False
                
            content_type = response.headers.get('content-type', '').lower()
            file_extension = ''
            
            if 'pdf' in content_type:
                file_extension = '.pdf'
            elif 'word' in content_type or 'msword' in content_type:
                file_extension = '.doc'
            elif 'excel' in content_type or 'spreadsheet' in content_type:
                file_extension = '.xls'
            else:
                parsed_url = urlparse(doc_info['url'])
                if '.' in parsed_url.path:
                    file_extension = os.path.splitext(parsed_url.path)[1]
                else:
                    file_extension = '.pdf' 
            
            filename = doc_info['filename']
            if not filename.endswith(file_extension):
                filename += file_extension
                
            filepath = os.path.join(tender_folder, filename)
            
            if os.path.exists(filepath):
                self.logger.info(f"File already exists: {filename}")
                return True
            
            with open(filepath, 'wb') as f:
                f.write(response.content)
                
            self.logger.info(f"Downloaded: {filename[:50]}")
            return True
            
        except Exception as e:
            self.logger.error(f"Error downloading {doc_info['url']}: {str(e)[:100]}")
            return False
            
    def download_documents_parallel(self, documents, tender_folder):
        downloaded_count = 0
        
        def download_worker(doc):
            if self.download_document(doc, tender_folder):
                return 1
            return 0
        
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            results = list(executor.map(download_worker, documents))
            downloaded_count = sum(results)
            
        return downloaded_count
            
    def scrape_tender(self, tender_info):
        self.logger.info(f"Scraping tender: {tender_info['publication_number']}")
        
        title_part = self.safe_filename(tender_info['title'][:30])
        if not title_part or title_part == "document":
            title_part = "tender_docs"
        
        folder_name = f"{tender_info['publication_number']}_{title_part}"
        tender_folder = os.path.join(self.download_folder, folder_name)
        
        if not os.path.exists(os.path.dirname(tender_folder)):
            os.makedirs(os.path.dirname(tender_folder), exist_ok=True)
        
        if not os.path.exists(tender_folder):
            os.makedirs(tender_folder, exist_ok=True)
            
        metadata_file = os.path.join(tender_folder, 'tender_info.json')
        with open(metadata_file, 'w', encoding='utf-8') as f:
            json.dump(tender_info, f, ensure_ascii=False, indent=2)
            
        documents = self.extract_documents_from_tender(tender_info['url'])
        
        if not documents:
            self.logger.warning(f"No documents found for tender {tender_info['publication_number']}")
            return 0
        
        downloaded_count = self.download_documents_parallel(documents, tender_folder)
        
        self.logger.info(f"Downloaded {downloaded_count}/{len(documents)} documents for tender {tender_info['publication_number']}")
        return downloaded_count
        
    def scrape_all_tenders(self, search_url, max_tenders=None):
        self.logger.info("Starting tender scraping process...")
        
        tender_links = self.extract_tender_links(search_url)
        
        if max_tenders:
            tender_links = tender_links[:max_tenders]
            
        self.logger.info(f"Will process {len(tender_links)} tenders")
        
        total_documents = 0
        successful_tenders = 0
        
        for i, tender_info in enumerate(tender_links, 1):
            try:
                self.logger.info(f"Processing tender {i}/{len(tender_links)}: {tender_info['publication_number']}")
                doc_count = self.scrape_tender(tender_info)
                total_documents += doc_count
                successful_tenders += 1
                
                time.sleep(0.5)
                
            except Exception as e:
                self.logger.error(f"Error processing tender {tender_info['publication_number']}: {str(e)[:100]}")
                continue
                
        self.logger.info(f"Scraping completed! Processed {successful_tenders} tenders, downloaded {total_documents} documents")
        return successful_tenders, total_documents

def main():
    scraper = IsraeliTenderScraper(max_workers=2) 
    
    search_url = "https://mr.gov.il/ilgstorefront/he/search/?q=%3AupdateDate%3Aarchive%3Afalse&text=&s=TENDER#"
    
    scraper.scrape_all_tenders(search_url)

if __name__ == "__main__":
    main()
