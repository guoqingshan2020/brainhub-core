import {mkdir,copyFile} from 'node:fs/promises';
await mkdir(new URL('./dist/src/',import.meta.url),{recursive:true});
for(const file of ['index.html','src/main.js','src/style.css','src/events.js','src/cards.js','src/design.js','src/search.js','src/sharing.js','src/portability.js','src/admin.js','src/book-preview.js','src/book-source-reader.js','src/source-block-inspector.js','src/book-knowledge.js']){
 await copyFile(new URL('./'+file,import.meta.url),new URL('./dist/'+file,import.meta.url));
}
console.log('Static web bundle built; no remote dependencies');
