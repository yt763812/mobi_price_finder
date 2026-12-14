"""Isolated text-only PDF extraction for public manufacturer documentation."""
import io
import resource
import sys


def main():
    resource.setrlimit(resource.RLIMIT_AS,(256*1024*1024,256*1024*1024))
    resource.setrlimit(resource.RLIMIT_CPU,(4,4))
    from pypdf import PdfReader
    body=sys.stdin.buffer.read(2_000_001)
    if len(body)>2_000_000 or not body.startswith(b'%PDF-'):return
    reader=PdfReader(io.BytesIO(body),strict=False)
    if reader.is_encrypted:return
    parts=[];remaining=180000
    for page in reader.pages[:12]:
        text=(page.extract_text() or '')[:remaining]
        parts.append(text)
        remaining-=len(text)
        if remaining<=0:break
    sys.stdout.write('\n'.join(parts))


if __name__=='__main__':main()
