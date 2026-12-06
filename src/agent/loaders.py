import pdfplumber
from .documents import Corpus, Document

class PDFLoader:
    """Read a PDF into a corpus, one document per page, ready for a vector store"""

    def __init__(self, pdf_path: str):
        """
        Initialize a PDFLoader instance

        Args:
            pdf_path: Path to the PDF file to read
        """
        self.pdf_path = pdf_path

    def load(self) -> Corpus:
        """
        Read the pages of the PDF

        Returns:
            A corpus holding one document per page, numbered from 1
        """

        corpus = Corpus()

        with pdfplumber.open(self.pdf_path) as pdf:
            for number, page in enumerate(pdf.pages, start=1):
                text = page.extract_text()

                # A page holding nothing but whitespace is worth nothing to a search
                if text and text.strip():
                    corpus.append(Document(id=str(number), content=text))

        return corpus
